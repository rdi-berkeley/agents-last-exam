import json
import os
from pathlib import Path
import subprocess
import tempfile
import time

import nibabel as nib
import numpy as np
from ale_verify import CheckResult, Verification

from metrics import (InvalidCandidate, LABELS, SCORING_VERSION, anatomy, bundle_inventory, inventory,
                     labelmap, product_pass, qc, qc_equal, rewards, sha)
from native_io import segmentation_file_valid


ROOT = Path(__file__).resolve().parent


def native(folder, ct_path, ct, candidate, directory, self_checks=False):
    directory.mkdir()
    canonical = nib.Nifti1Image(candidate, ct.affine)
    canonical.header.set_xyzt_units('mm')
    canonical.set_sform(ct.affine, 1)
    canonical.set_qform(ct.affine, 0)
    canonical_path = directory / 'canonical-labels.nii.gz'
    nib.save(canonical, canonical_path)
    bundle_valid = True
    diagnostic = ''
    try:
        bundle_inventory(folder / 'scene.mrb')
    except InvalidCandidate as error:
        bundle_valid = False
        diagnostic = str(error)
    segmentation_valid = segmentation_file_valid(folder / 'final.seg.nrrd')
    configuration = {
        'ct': str(ct_path), 'labels': str(canonical_path),
        'segmentation': str(folder / 'final.seg.nrrd'), 'scene': str(folder / 'scene.mrb'),
        'bundle_valid': bundle_valid, 'temporary': str(directory / 'slicer-temp'),
        'segmentation_valid': segmentation_valid,
        'self_checks': self_checks,
    }
    if self_checks:
        import nrrd

        raster, header = nrrd.read(str(folder / 'final.seg.nrrd'))
        foreground = np.nonzero(raster)
        lower = np.array([int(axis.min()) for axis in foreground])
        upper = np.array([int(axis.max()) + 1 for axis in foreground])
        cropped = raster[tuple(slice(start, stop) for start, stop in zip(lower, upper))]
        header['space origin'] = header['space origin'] + lower @ header['space directions']
        header['Segmentation_ReferenceImageExtentOffset'] = '0 0 0'
        extent = ' '.join(str(value) for size in cropped.shape for value in (0, size - 1))
        for key in header:
            if key.startswith('Segment') and key.endswith('_Extent'):
                header[key] = extent
        cropped_path = directory / 'cropped.seg.nrrd'
        nrrd.write(str(cropped_path), cropped, header=header)
        if not segmentation_file_valid(cropped_path):
            raise RuntimeError('Valid cropped native fixture failed NRRD inspection')
        configuration['cropped_segmentation'] = str(cropped_path)
    config_path = directory / 'configuration.json'
    config_path.write_text(json.dumps(configuration))
    receipt = directory / 'native.json'
    environment = dict(os.environ, NATIVE_CONFIG=str(config_path), NATIVE_RECEIPT=str(receipt))
    with (directory / 'slicer.log').open('w') as log:
        result = subprocess.run(
            ['/opt/slicer/Slicer', '--no-splash', '--no-main-window', '--disable-settings',
             '--ignore-slicerrc', '--python-script', str(ROOT / 'native.py')],
            env=environment, stdout=log, stderr=subprocess.STDOUT, timeout=240)
    if not receipt.is_file():
        log_tail = (directory / 'slicer.log').read_text(errors='replace')[-12000:]
        raise RuntimeError(f'Slicer produced no receipt (exit {result.returncode}): {log_tail}')
    data = json.loads(receipt.read_text())
    if 'tool_error' in data:
        raise RuntimeError(f'Slicer inspection failed: {data["tool_error"]}')
    if result.returncode != 0:
        log_tail = (directory / 'slicer.log').read_text(errors='replace')[-12000:]
        raise RuntimeError(f'Slicer failed after writing its receipt (exit {result.returncode}): {log_tail}')
    checks = data['checks']
    if self_checks:
        for filename in ['alternative.seg.nrrd', 'alternative-raw.seg.nrrd']:
            if not segmentation_file_valid(directory / 'slicer-temp' / filename):
                raise RuntimeError(f'Valid native alternative failed NRRD inspection: {filename}')
    scene_ok = bundle_valid and all(checks[key] for key in
                                   ['ct_equal', 'initial_empty', 'scene_mask_equal', 'untransformed'])
    return bool(scene_ok), bool(checks['standalone']), {
        'native': data, 'bundle_diagnostic': diagnostic,
        'segmentation_diagnostic': '' if segmentation_valid else 'Invalid NRRD header or payload',
    }


def assess(folder, ct_path, ct, values, reference, directory, self_checks=False):
    problem = inventory(folder)
    if problem:
        return rewards({}, False, False, False), {}, {'rejection': problem}
    try:
        candidate = labelmap(folder / 'final_labels.nii.gz', ct)
    except InvalidCandidate as error:
        return rewards({}, False, False, False), {}, {'rejection': str(error)}
    if not candidate.any():
        return rewards({}, False, False, False), {}, {'rejection': 'Empty NIfTI'}
    metrics = anatomy(candidate, reference, ct.affine)
    report_ok = qc_equal(qc(candidate, ct, values), folder / 'muscle_qc.json')
    scene_ok, standalone_ok, detail = native(folder, ct_path, ct, candidate, directory, self_checks)
    detail['metrics'] = metrics
    return rewards(metrics, scene_ok, standalone_ok, report_ok), metrics, detail


def frozen_preflight():
    frozen = json.loads((ROOT / 'assets/frozen.json').read_text())
    for group, folder in [('input_sha256', 'input'), ('review_sha256', 'review')]:
        for name, expected in frozen[group].items():
            path = ROOT / 'assets' / folder / name
            if sha(path) != expected:
                raise RuntimeError(f'Frozen source integrity failure: {path}')


def check_result(name, score, metrics, detail):
    diagnostic = {'criterion': name, 'score': score, 'scoring_version': SCORING_VERSION}
    if '.' in name:
        muscle, measurement = name.rsplit('.', 1)
        diagnostic['measurement'] = metrics.get(muscle, {}).get(measurement)
    if name in {'scene', 'standalone'}:
        diagnostic['native_checks'] = detail.get('native', {}).get('checks', {})
        key = 'bundle_diagnostic' if name == 'scene' else 'segmentation_diagnostic'
        diagnostic[key] = detail.get(key, '')[:500]
    if 'rejection' in detail:
        diagnostic['rejection'] = detail['rejection'][:500]
    raw = {'native_self_checks': detail['native_self_checks']} if name == 'scene' else None
    return CheckResult(score=score, diagnostic=json.dumps(diagnostic, ensure_ascii=False), raw_value=raw)


def main():
    started = time.monotonic()
    frozen_preflight()
    ct_path = ROOT / 'assets/input/input/ct.nii.gz'
    reference_folder = ROOT / 'assets/review/reference'
    ct = nib.load(ct_path)
    values = np.asanyarray(ct.dataobj)
    reference = labelmap(reference_folder / 'final_labels.nii.gz', ct)
    directory = Path(tempfile.mkdtemp(prefix='inspection-', dir=ROOT))
    reference_scores, reference_metrics, reference_detail = assess(
        reference_folder, ct_path, ct, values, reference, directory / 'reference', self_checks=True)
    (directory / 'reference-preflight.json').write_text(json.dumps(reference_detail, indent=2))
    if not all(value == 1 for value in reference_scores.values()):
        raise RuntimeError(f'Protected reference does not receive full credit: {reference_scores}')
    scores, metrics, detail = assess(
        Path('/home/user/output'), ct_path, ct, values, reference, directory / 'candidate')
    detail['reference_preflight'] = reference_scores
    detail['native_self_checks'] = reference_detail['native']['self_checks']
    detail['scoring_version'] = SCORING_VERSION
    detail['elapsed_seconds'] = time.monotonic() - started
    (ROOT / 'inspection.json').write_text(json.dumps(detail, indent=2))
    verification = Verification()
    for name, score in scores.items():
        weight = {'scene': 10, 'standalone': 4, 'qc': 6}.get(name, 10)
        verification.check(name, check_result(name, score, metrics, detail), weight=weight)
    for name, measures in metrics.items():
        for measure, value in measures.items():
            verification.stat(name + '.' + measure + '.raw', value)
    verification.stat('work_product_pass', product_pass(scores, metrics))
    verification.stat('verify_seconds', detail['elapsed_seconds'])
    verification.aggregate('overall')
    verification.write()


if __name__ == '__main__':
    main()
