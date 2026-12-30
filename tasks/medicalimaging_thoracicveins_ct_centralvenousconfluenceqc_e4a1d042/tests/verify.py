import json
import os
from pathlib import Path
import subprocess
import time

import nibabel as nib

from measure import (CandidateError, WEIGHTS, inventory, load_labels, measurements,
                     report_equal, score_items, sha256, work_product_pass)

ROOT = Path(__file__).resolve().parent
SCENE_CHECKS = ['ct_equal', 'initial_empty', 'scene_mask_equal', 'junction_markups', 'self_contained']


def validate_receipt(receipt):
    required = set(SCENE_CHECKS) | {'standalone_mask_equal'}
    if (not isinstance(receipt, dict)
            or set(receipt) != {'schema_version', 'status', 'checks', 'diagnostics', 'slicer_version'}
            or type(receipt.get('schema_version')) is not int or receipt['schema_version'] != 1
            or receipt.get('status') != 'completed'
            or not isinstance(receipt.get('checks'), dict)
            or set(receipt['checks']) != required
            or any(type(value) is not bool for value in receipt['checks'].values())
            or not isinstance(receipt.get('diagnostics'), dict)
            or any(not isinstance(key, str) or not isinstance(value, str)
                   for key, value in receipt['diagnostics'].items())
            or not isinstance(receipt.get('slicer_version'), str)
            or not receipt['slicer_version']):
        raise RuntimeError('Incomplete or invalid native verification receipt')
    return receipt


def frozen_preflight(public, expert):
    frozen = json.loads((expert / 'frozen.json').read_text())
    revised = json.loads((ROOT / 'public-inputs.json').read_text())
    for group, root in [('input_sha256', public), ('review_sha256', expert)]:
        for name, expected in frozen[group].items():
            if group == 'input_sha256' and name in revised:
                if sha256(ROOT / 'assets/original-public' / name) != expected:
                    raise RuntimeError(f'Frozen original public text hash mismatch: {name}')
                expected = revised[name]
            if sha256(root / name) != expected:
                raise RuntimeError(f'Frozen supplied asset hash mismatch: {group}/{name}')


def native(folder, ct_path, report, records):
    records.mkdir(parents=True, exist_ok=True)
    receipt = records / 'native.json'
    receipt.unlink(missing_ok=True)
    points = [{'name': name, 'ras': [entry['centroid_ras_mm'][axis] for axis in 'RAS']}
              for name, entry in report['junctions'].items() if entry['centroid_ras_mm'] is not None]
    job = {'folder': str(folder.resolve()), 'ct': str(ct_path.resolve()), 'points': points,
           'receipt': str(receipt.resolve())}
    job_path = records / 'job.json'
    job_path.write_text(json.dumps(job))
    environment = dict(os.environ, MEDSEG_NATIVE_JOB=str(job_path.resolve()),
                       OMP_NUM_THREADS='2', OPENBLAS_NUM_THREADS='2', ITK_GLOBAL_DEFAULT_NUMBER_OF_THREADS='2')
    with (records / 'slicer.log').open('wb') as log:
        process = subprocess.run(['xvfb-run', '-a', 'Slicer', '--no-splash', '--no-main-window',
                                  '--disable-settings', '--ignore-slicerrc', '--python-script',
                                  str(ROOT / 'native_check.py')], env=environment,
                                 stdout=log, stderr=subprocess.STDOUT, timeout=240)
    if not receipt.is_file() or process.returncode != 0:
        log_tail = (records / 'slicer.log').read_text(errors='replace')[-6000:]
        raise RuntimeError(f'Native application failed without a reliable receipt: {records}, exit {process.returncode}\n{log_tail}')
    return validate_receipt(json.loads(receipt.read_text()))


def evaluate(folder, ct, reference, native_check):
    reason = inventory(folder)
    if reason:
        return dict.fromkeys(WEIGHTS, 0.0), {'rejection': reason, 'work_product_pass': False}
    try:
        candidate = load_labels(folder / 'final_labels.nii.gz', ct)
    except CandidateError as error:
        return dict.fromkeys(WEIGHTS, 0.0), {'rejection': str(error), 'work_product_pass': False}
    if not candidate.any():
        return dict.fromkeys(WEIGHTS, 0.0), {'rejection': 'Wholly empty labelmap', 'work_product_pass': False}
    report, metrics = measurements(candidate, ct, reference)
    all_labels = all(entry['voxel_count'] > 0 for entry in report['veins'].values())
    receipt = validate_receipt(native_check(report))
    checks = receipt['checks']
    scene = all_labels and all(checks[name] for name in SCENE_CHECKS)
    segmentation = all_labels and checks['standalone_mask_equal']
    report_ok = all_labels and report_equal(folder / 'venous_qc.json', report)
    scores = score_items(metrics, scene, segmentation, report_ok)
    return scores, {'metrics': metrics, 'report_expected': report, 'native': receipt,
                    'all_labels_present': all_labels, 'work_product_pass': work_product_pass(scores, metrics)}


def main():
    from ale_verify import CheckResult, Verification

    started = time.monotonic()
    public = Path('/home/user')
    expert = ROOT / 'assets/expert'
    records = ROOT / 'records'
    frozen_preflight(public, expert)
    ct_path = public / 'input/ct.nii.gz'
    ct = nib.load(ct_path)
    reference_folder = expert / 'reference'
    reference = load_labels(reference_folder / 'final_labels.nii.gz', ct)
    reference_scores, reference_details = evaluate(reference_folder, ct, reference,
        lambda report: native(reference_folder, ct_path, report, records / 'reference'))
    if not all(value == 1 for value in reference_scores.values()) or not reference_details['work_product_pass']:
        raise RuntimeError(f'Frozen expert native reference preflight failed: {reference_details}')
    output = public / 'output'
    scores, details = evaluate(output, ct, reference,
        lambda report: native(output, ct_path, report, records / 'candidate'))
    details['reference_preflight'] = reference_scores
    details['elapsed_seconds'] = time.monotonic() - started
    (records / 'details.json').write_text(json.dumps(details, indent=2, allow_nan=False) + '\n')
    verification = Verification()
    for name, weight in WEIGHTS.items():
        verification.check(name, CheckResult(score=scores[name],
            diagnostic=details.get('rejection', 'Computed from original-grid masks and native reopened files'),
            raw_value=details.get('metrics', {})), weight=weight)
    verification.stat('work_product_pass', details['work_product_pass'])
    verification.stat('elapsed_seconds', details['elapsed_seconds'])
    verification.stat('reference_preflight_pass', True)
    if 'native' in details:
        for name, passed in details['native']['checks'].items():
            verification.stat('native_' + name, passed)
    verification.aggregate('overall')
    verification.write()
    print(json.dumps(details, allow_nan=False), flush=True)


if __name__ == '__main__':
    main()
