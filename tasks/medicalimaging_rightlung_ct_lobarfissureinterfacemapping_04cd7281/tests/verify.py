import gzip
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import time
import zlib

import nibabel as nib
import numpy as np

from contract import FILES, LABELS
from metrics import anatomy, labelmap, report_fields_equal, sha, strict_json
from method_review import judge_method
from scoring import professional_scores, qualification_points, work_product_pass

CRITERIA = {'lobe_dice': 28, 'interface_localization': 32, 'directional_area': 20,
            'nifti_grid': 4, 'editable_scene': 7, 'nrrd_exchange': 4, 'reports': 5}
REWARDS = (*CRITERIA, 'segment_order')
SCENE_CHECKS = ('ct_equal', 'initial_empty', 'scene_mask_equal', 'interface_models_equal',
                'measurement_table_equal', 'self_contained')


def inventory(folder):
    try:
        mode = folder.lstat().st_mode
    except FileNotFoundError:
        return 'Output directory missing'
    if not stat.S_ISDIR(mode):
        return 'Output is not an ordinary directory'
    entries = {entry.name: entry.lstat() for entry in folder.iterdir()}
    if set(entries) != FILES:
        return 'Inventory mismatch: ' + str(sorted(set(entries) ^ FILES))
    if any(not stat.S_ISREG(entry.st_mode) or entry.st_size == 0 for entry in entries.values()):
        return 'Nonregular or zero-byte output'
    return None


def run_native(folder, ct_path, records, selfcheck=False):
    records.mkdir(parents=True, exist_ok=False)
    receipt = records / 'native.json'
    request = records / 'request.json'
    request.write_text(json.dumps({'submission': str(folder.resolve()), 'ct': str(ct_path.resolve()),
                                   'receipt': str(receipt.resolve()), 'selfcheck': selfcheck}))
    environment = dict(os.environ, MEDSEG_REQUEST=str(request.resolve()),
                       TMPDIR=str(records.resolve()), TMP=str(records.resolve()), TEMP=str(records.resolve()))
    with (records / 'slicer.log').open('wb') as log:
        process = subprocess.run(['xvfb-run', '-a', 'Slicer', '--no-splash', '--no-main-window',
                                  '--disable-settings', '--ignore-slicerrc', '--python-script',
                                  str(Path(__file__).with_name('native.py').resolve())],
                                 env=environment, stdout=log, stderr=subprocess.STDOUT, timeout=300)
    if not receipt.is_file():
        raise RuntimeError(f'Slicer failed without receipt, exit={process.returncode}; see {records / "slicer.log"}')
    result = json.loads(receipt.read_text())
    if 'fatal' in result:
        raise RuntimeError('Native inspection failure: ' + result['fatal'])
    if process.returncode != 0 or result['slicer_version'] != '5.12.4':
        raise RuntimeError(f'Native toolchain failed: {process.returncode}; {result}')
    return result


def candidate_labels(path, ct):
    try:
        with gzip.open(path, 'rb') as stream:
            while stream.read(1024 * 1024):
                pass
        return labelmap(path, ct), None
    except (ValueError, EOFError, gzip.BadGzipFile, zlib.error, nib.filebasedimages.ImageFileError) as error:
        return None, str(error)
    except OSError as error:
        if str(error).startswith('Expected ') and ' bytes, got ' in str(error):
            return None, str(error)
        raise


def inspect_submission(folder, ct_path, reference, records, native_runner=run_native):
    scores = dict.fromkeys(REWARDS, 0.0)
    invalid = inventory(folder)
    if invalid:
        return scores, {'invalid_submission': invalid, 'work_product_pass': False}
    sealed = {name: sha(folder / name) for name in sorted(FILES)}
    ct = nib.load(ct_path)
    labels, invalid = candidate_labels(folder / 'final_labels.nii.gz', ct)
    if invalid or not np.any(labels):
        return scores, {'invalid_grid_or_empty': invalid or 'All-background labels', 'work_product_pass': False}
    metrics = anatomy(labels, reference, ct.affine)
    scores.update(professional_scores(metrics))
    scores['nifti_grid'] = 1.0
    scores['reports'] = float(report_fields_equal(folder, labels, ct, np.asanyarray(ct.dataobj), ct_path))
    native = native_runner(folder, ct_path, records)
    checks = native['checks']
    scores['editable_scene'] = float(all(checks.get(key) is True for key in SCENE_CHECKS))
    scores['nrrd_exchange'] = float(checks.get('standalone_mask_equal') is True)
    scores['segment_order'] = float(checks.get('standalone_segment_order') is True and checks.get('scene_segment_order') is True)
    if sealed != {name: sha(folder / name) for name in sorted(FILES)}:
        raise RuntimeError('Captured output changed during grading')
    if checks.get('native_incompatible'):
        return dict.fromkeys(REWARDS, 0.0), {'invalid_grid_or_empty': checks['native_incompatible'],
                                           'native': native, 'sealed_sha256': sealed, 'work_product_pass': False}
    return scores, {'metrics': metrics, 'native': native, 'sealed_sha256': sealed,
                    'report_fields_pass': bool(scores['reports']),
                    'all_labels_present': all(np.any(labels == code) for code in LABELS)}


def finalize_scores(scores, evidence):
    evidence['total_points'] = sum(scores[name] * weight for name, weight in CRITERIA.items())
    evidence['qualification_points'] = (qualification_points(evidence['metrics'], scores)
                                         if 'metrics' in evidence else 0.0)
    evidence['work_product_pass'] = ('metrics' in evidence
                                     and work_product_pass(evidence['metrics'], scores, evidence['all_labels_present']))


def preflight(assets, ct_path, input_folder, records):
    frozen = json.loads((assets / 'frozen.json').read_text())
    for name, expected in frozen['input_sha256'].items():
        if name.startswith('input/') and sha(input_folder / name.removeprefix('input/')) != expected:
            raise RuntimeError('Source hash mismatch: ' + name)
    for name, expected in frozen['review_sha256'].items():
        if name.startswith('reference/') and sha(assets / name) != expected:
            raise RuntimeError('Protected reference hash mismatch: ' + name)
    ct = nib.load(ct_path)
    reference = labelmap(assets / 'reference/final_labels.nii.gz', ct)
    for code, name in LABELS.items():
        source = nib.load(assets / 'source_masks' / (name + '.nii.gz'))
        if not (np.allclose(source.affine, ct.affine, atol=1e-4, rtol=0)
                and np.array_equal(np.asarray(source.dataobj) != 0, reference == code)):
            raise RuntimeError('Frozen source partition mismatch: ' + name)
    scores, evidence = inspect_submission(assets / 'reference', ct_path, reference, records,
                             native_runner=lambda folder, source, destination: run_native(folder, source, destination, selfcheck=True))
    finalize_scores(scores, evidence)
    if not all(value == 1 for value in scores.values()) or not evidence['work_product_pass']:
        raise RuntimeError('Reference preflight failed: ' + json.dumps({'scores': scores, 'evidence': evidence}))
    return reference, evidence


def main():
    from ale_verify import CheckResult, EvidenceReference, Verification
    started = time.monotonic()
    stage = Path(__file__).resolve().parent
    workspace = Path('/home/user/workspace')
    records = Path(tempfile.mkdtemp(prefix='inspection-', dir=stage))
    ct_path = workspace / 'input/ct.nii.gz'
    reference, preflight_evidence = preflight(stage / 'assets', ct_path, workspace / 'input', records / 'reference')
    folder = workspace / 'output'
    scores, evidence = inspect_submission(folder, ct_path, reference, records / 'candidate')
    verification = Verification()
    method_judged = scores['reports'] == 1.0
    if method_judged:
        scores['reports'] = judge_method(verification, strict_json(folder / 'provenance.json')['method'], records)
        evidence['method_semantics_pass'] = bool(scores['reports'])
    if 'sealed_sha256' in evidence and evidence['sealed_sha256'] != {name: sha(folder / name) for name in sorted(FILES)}:
        raise RuntimeError('Captured output changed during method review')
    finalize_scores(scores, evidence)
    (records / 'audit.json').write_text(json.dumps({'reference': preflight_evidence, 'candidate': evidence}, indent=2))
    for name, weight in {**CRITERIA, 'segment_order': 1}.items():
        if name == 'reports' and method_judged:
            continue
        raw_value = (evidence.get('metrics') if name in ('lobe_dice', 'interface_localization', 'directional_area')
                     else evidence.get('native'))
        if name == 'editable_scene':
            raw_value = {'candidate_native': evidence.get('native'),
                         'reference_native_selfchecks': preflight_evidence['native']['native_selfchecks']}
        if name == 'reports':
            raw_value = {'report_fields_pass': evidence.get('report_fields_pass', False)}
        verification.check(name, CheckResult(scores[name], diagnostic=json.dumps(evidence.get('invalid_submission',
                           evidence.get('invalid_grid_or_empty', 'See audit and raw criterion evidence'))),
                           raw_value=raw_value, evidence=(EvidenceReference(
                               kind='file', location=str(records / 'audit.json'),
                               sha256='sha256:' + sha(records / 'audit.json'), size_bytes=(records / 'audit.json').stat().st_size),)), weight=weight)
    verification.stat('work_product_pass', float(evidence['work_product_pass']))
    verification.stat('qualification_points', evidence['qualification_points'])
    verification.stat('duration_seconds', time.monotonic() - started)
    verification.aggregate('overall', inputs=list(CRITERIA))
    verification.write()


if __name__ == '__main__':
    main()
