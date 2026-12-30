import json
import os
from pathlib import Path
import subprocess
import tempfile
import time

import nibabel as nib
import numpy as np

from metrics import (InvalidCandidate, LABELS, WEIGHTS, accepted, anatomy, check_reports,
                     inventory, labels_from_file, measurements, score_items, sha256)


def native_check(folder, ct_path, scratch):
    scratch.mkdir(parents=True, exist_ok=True)
    result_path = scratch / 'native-result.json'
    environment = dict(os.environ, MEDSEG_SUBMISSION=str(folder.resolve()), MEDSEG_CT=str(ct_path.resolve()),
                       MEDSEG_SCRATCH=str(scratch / 'slicer'), MEDSEG_NATIVE_RESULT=str(result_path),
                       QTWEBENGINE_DISABLE_SANDBOX='1', LIBGL_ALWAYS_SOFTWARE='1')
    with (scratch / 'native.log').open('w') as log:
        completed = subprocess.run(['/opt/slicer/Slicer', '--no-splash', '--no-main-window',
                                    '--disable-cli-modules', '--python-script', str(Path('native.py').resolve())],
                                   env=environment, stdout=log, stderr=subprocess.STDOUT, timeout=360, check=False)
    if completed.returncode != 0:
        with (scratch / 'native.log').open('rb') as stream:
            stream.seek(0, 2)
            stream.seek(max(0, stream.tell() - 6000))
            tail = stream.read().decode('utf-8', errors='replace')
        raise RuntimeError(f'Slicer inspection failed ({completed.returncode}); {tail}')
    result = json.loads(result_path.read_text())
    if any(type(result.get(key)) is not bool for key in ('scene', 'segmentation')):
        raise RuntimeError('Native inspection returned an invalid verdict')
    return result


def preflight(assets, public_input, scratch):
    hashes = json.loads((assets / 'hashes.json').read_text())
    for name, expected in hashes.items():
        if name == 'slicer_archive':
            continue
        if name.startswith('input/input/'):
            path = public_input / name.removeprefix('input/input/')
        elif name.startswith('input/'):
            path = public_input.parent / 'data-license' / name.removeprefix('input/')
        elif name.startswith('evaluator/'):
            path = assets.parent / name.removeprefix('evaluator/')
        else:
            path = assets / name
        if sha256(path) != expected:
            raise RuntimeError('Immutable asset hash mismatch: ' + name)
    ct_path = public_input / 'ct.nii.gz'
    ct = nib.load(ct_path)
    values = np.asarray(ct.dataobj)
    reference_folder = assets / 'reference'
    reference = labels_from_file(reference_folder / 'final_labels.nii.gz', ct)
    source_combined = np.zeros(ct.shape, dtype=np.uint8)
    for label, name in LABELS.items():
        source = nib.load(assets / 'source_masks' / (name + '.nii.gz'))
        if source.shape != ct.shape or not np.allclose(source.affine, ct.affine, atol=0.0001, rtol=0):
            raise RuntimeError('Protected source mask geometry mismatch')
        source_combined[np.asarray(source.dataobj) != 0] = label
    if not np.array_equal(reference, source_combined):
        raise RuntimeError('Protected reference differs from supplied original masks and precedence')
    del source_combined
    valid, detail = inventory(reference_folder)
    if not valid:
        raise RuntimeError('Protected reference inventory: ' + detail)
    rows, qc = measurements(reference, ct, values)
    check_reports(reference_folder, rows, qc, sha256(ct_path))
    native = native_check(reference_folder, ct_path, scratch / 'reference')
    if not native['scene'] or not native['segmentation']:
        raise RuntimeError('Reference native preflight failed: ' + json.dumps(native))
    if any(not np.any(reference == label) for label in LABELS):
        raise RuntimeError('Protected reference has an empty target')
    return ct, values, reference


def evaluate(folder, ct, values, reference, ct_path, scratch):
    valid, detail = inventory(folder)
    if not valid:
        return dict.fromkeys(WEIGHTS, 0.0), False, {'inventory': detail}
    try:
        labels = labels_from_file(folder / 'final_labels.nii.gz', ct)
    except InvalidCandidate as error:
        return dict.fromkeys(WEIGHTS, 0.0), False, {'labels': str(error)}
    if not np.any(labels):
        return dict.fromkeys(WEIGHTS, 0.0), False, {'labels': 'Wholly empty labelmap'}
    anatomical = anatomy(labels, reference, ct.affine)
    rows, qc = measurements(labels, ct, values)
    report_ok, report_detail = True, 'Recomputed all CSV, spatial QC, gas and provenance fields'
    try:
        check_reports(folder, rows, qc, sha256(ct_path))
    except InvalidCandidate as error:
        report_ok, report_detail = False, str(error)
    native = native_check(folder, ct_path, scratch / 'candidate')
    scores = score_items(anatomical, native, report_ok)
    return scores, accepted(scores, anatomical), {'anatomy': anatomical, 'native': native, 'reports': report_detail}


def main():
    from ale_verify import CheckResult, Verification

    started = time.monotonic()
    scratch = Path(tempfile.mkdtemp(prefix='medseg-verify-')).resolve()
    assets = Path('assets').resolve()
    public_input = Path('/home/user/input')
    ct, values, reference = preflight(assets, public_input, scratch)
    scores, acceptance, details = evaluate(Path('/home/user/output'), ct, values, reference,
                                          public_input / 'ct.nii.gz', scratch)
    verification = Verification()
    for name, weight in WEIGHTS.items():
        if name.endswith(('_dice', '_surface')):
            class_name, metric = name.rsplit('_', 1)
            evidence = details.get('anatomy', {}).get(class_name, details)
        elif name in ('native_scene', 'editable_segmentation'):
            evidence = details.get('native', details)
        else:
            evidence = details.get('reports', details)
        verification.check(name, CheckResult(score=scores[name], diagnostic=json.dumps(evidence)[:1900], raw_value=evidence), weight=weight)
    verification.aggregate('overall', inputs=list(WEIGHTS))
    verification.check('acceptance', CheckResult(score=float(acceptance), diagnostic='>=85 points, all delivery, nonempty targets, Dice >=.85 and coverage >=.70 for each class'))
    verification.stat('reference_preflight', 1)
    verification.stat('verify_seconds', time.monotonic() - started)
    verification.write()


if __name__ == '__main__':
    main()
