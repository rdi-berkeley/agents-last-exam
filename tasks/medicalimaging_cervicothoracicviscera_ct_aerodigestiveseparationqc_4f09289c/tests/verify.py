import json
import os
from pathlib import Path
import subprocess
import time

import nibabel as nib
import numpy as np

from metrics import (InvalidCandidate, LABELS, WEIGHTS, accepted, anatomy, bands, inventory,
                     load_labels, reports_equal, sha256, work_product_points)
from native_contract import validate_receipt
from scope import case_scope


def native(folder, ct_path, stage, record_name):
    record = stage / 'native-records' / record_name
    record.mkdir(parents=True, exist_ok=True)
    (record / 'tmp').mkdir(exist_ok=True)
    request_path = record / 'request.json'
    receipt_path = record / 'receipt.json'
    if receipt_path.exists():
        receipt_path.unlink()
    request = {'ct': str(ct_path), 'submission': str(folder), 'temporary': str(record / 'tmp'),
               'self_checks': record_name == 'reference', 'candidate': record_name == 'candidate',
               'receipt': str(receipt_path)}
    request_path.write_text(json.dumps(request))
    env = dict(os.environ, NATIVE_REQUEST=str(request_path), QT_QPA_PLATFORM='xcb',
               TMPDIR=str(record / 'tmp'), TMP=str(record / 'tmp'), TEMP=str(record / 'tmp'),
               OPENBLAS_NUM_THREADS='1', OMP_NUM_THREADS='1', ITK_GLOBAL_DEFAULT_NUMBER_OF_THREADS='2')
    with (record / 'slicer.log').open('wb') as log:
        process = subprocess.run(['xvfb-run', '-a', '-s', '-screen 0 1280x1024x24 -nolisten tcp',
                                  '/opt/slicer/Slicer', '--no-main-window', '--no-splash',
                                  '--disable-settings', '--ignore-slicerrc', '--python-script',
                                  str(stage / 'native.py')], env=env, stdout=log,
                                 stderr=subprocess.STDOUT, timeout=240, check=False)
    if not receipt_path.is_file():
        with (record / 'slicer.log').open('rb') as log:
            log.seek(max(0, log.seek(0, 2) - 12000))
            tail = log.read().decode('utf-8', errors='replace')
        raise RuntimeError(f'Native inspection produced no receipt; exit={process.returncode}; log={tail}')
    receipt = json.loads(receipt_path.read_text())
    if process.returncode:
        raise RuntimeError('Native inspection tool failure: ' + json.dumps(receipt))
    expected = {name: sha256(folder / name) for name in ('scene.mrb', 'final.seg.nrrd', 'final_labels.nii.gz')}
    return validate_receipt(receipt, expected, require_self_checks=record_name == 'reference')


def frozen_preflight(stage, input_folder):
    assets = stage / 'assets'
    frozen = json.loads((assets / 'frozen.json').read_text())
    checked = {}
    for name, expected in frozen['input_sha256'].items():
        path = input_folder / name.removeprefix('input/') if name.startswith('input/') else assets / 'input-documents' / name
        actual = sha256(path)
        if actual != expected:
            raise RuntimeError('Frozen original input changed: ' + name)
        checked['input/' + name] = actual
    for name, expected in frozen['review_sha256'].items():
        path = assets / name if name.startswith('reference/') else assets / 'source-evaluator' / name
        actual = sha256(path)
        if actual != expected:
            raise RuntimeError('Frozen expert artifact/evaluator changed: ' + name)
        checked['review/' + name] = actual
    anchor = json.loads((assets / 'independent-receipt.json').read_text())
    for name, expected in anchor['sealed_sha256'].items():
        actual = sha256(assets / 'independent-anchor' / name)
        if actual != expected:
            raise RuntimeError('Frozen independent calibration artifact changed: ' + name)
        checked['independent-anchor/' + name] = actual
    return checked


def score(folder, ct_path, reference, ct, values, stage, record_name):
    scores = {name: 0.0 for name in WEIGHTS}
    scores['case_scope'] = 0.0
    details = {'inventory': inventory(folder), 'work_product_pass': False, 'work_product_points': 0.0}
    if any(details['inventory'].values()):
        details['reason'] = 'Invalid six-file inventory'
        return scores, details
    try:
        labels = load_labels(folder / 'final_labels.nii.gz', ct)
    except InvalidCandidate as error:
        details['reason'] = str(error)
        return scores, details
    details['grid_valid'] = True
    if not labels.any():
        details['reason'] = 'Wholly empty label image'
        return scores, details
    metrics, computed = anatomy(labels, reference, ct.affine)
    scores.update(bands(metrics))
    scope_ok, scope_evidence = case_scope(labels, ct.affine, reference)
    scores['case_scope'] = float(scope_ok)
    # An incorrect terminal boundary earns at most the admission rubric's
    # half-credit surface level for that class. Keep measured coverage intact.
    for name, valid in scope_evidence['in_scope'].items():
        metrics[name]['in_scope'] = valid
        if not valid:
            key = name + '_surface'
            scores[key] = min(scores[key], .5)
    report_ok, report_errors = reports_equal(folder, labels, ct, values, sha256(ct_path), computed)
    scores['reports'] = float(report_ok)
    receipt = native(folder, ct_path, stage, record_name)
    scores['scene'] = float(receipt['checks']['scene'])
    scores['standalone'] = float(receipt['checks']['standalone_mask_equal'])
    details.update(metrics=metrics, case_scope=scope_evidence, report_errors=report_errors, native=receipt,
                   all_labels_present=all(item['voxel_count'] > 0 for item in metrics.values()),
                   work_product_points=work_product_points(scores, metrics),
                   work_product_pass=accepted(scores, metrics))
    return scores, details


def main():
    from ale_verify import CheckResult, Verification

    started = time.monotonic()
    stage = Path(__file__).resolve().parent
    input_folder = Path('/home/user/input')
    ct_path = input_folder / 'ct.nii.gz'
    frozen = frozen_preflight(stage, input_folder)
    ct = nib.load(ct_path)
    values = np.asarray(ct.dataobj)
    reference_folder = stage / 'assets/reference'
    reference = load_labels(reference_folder / 'final_labels.nii.gz', ct)
    preflight_scores, preflight = score(reference_folder, ct_path, reference, ct, values, stage, 'reference')
    if not all(value == 1 for value in preflight_scores.values()) or not preflight['work_product_pass']:
        raise RuntimeError('Protected reference failed fresh 100-point native preflight: ' + json.dumps(preflight))
    print('REFERENCE_PREFLIGHT ' + json.dumps(preflight['native']), flush=True)
    anchor_scores, anchor = score(stage / 'assets/independent-anchor', ct_path, reference,
                                  ct, values, stage, 'independent-anchor')
    anchor_points = sum(anchor_scores[name] * weight for name, weight in WEIGHTS.items())
    if (not anchor.get('grid_valid') or not anchor.get('all_labels_present')
            or any(anchor_scores[name] != 1 for name in ('scene', 'standalone', 'reports'))):
        raise RuntimeError('Independent calibration anchor failed its original-grid/nonempty/full-delivery check: ' + json.dumps(anchor))
    print('INDEPENDENT_ANCHOR ' + json.dumps({'points': anchor_points,
          'work_product_points': anchor['work_product_points'], 'native': anchor['native']}), flush=True)
    scores, details = score(Path('/home/user/output'), ct_path, reference, ct, values, stage, 'candidate')
    audit = {'frozen_hashes': frozen, 'reference_preflight': preflight, 'independent_anchor': anchor,
             'candidate': details, 'scores': scores, 'elapsed_seconds': time.monotonic() - started}
    (stage / 'audit.json').write_text(json.dumps(audit, indent=2, allow_nan=False) + '\n')
    verification = Verification()
    for name, weight in WEIGHTS.items():
        if 'metrics' not in details:
            evidence = {'reason': details.get('reason'), 'inventory': details['inventory']}
        elif name in ('scene', 'standalone'):
            evidence = details.get('native', details.get('reason', 'Not inspected'))
        elif name == 'reports':
            evidence = details.get('report_errors', details.get('reason', 'Not inspected'))
        else:
            target = next(label for label in LABELS.values() if name.startswith(label + '_'))
            evidence = details.get('metrics', {}).get(target, details.get('reason', 'Not inspected'))
        diagnostic = 'Continuous accuracy / binary delivery rubric'
        if name.endswith('_surface') and 'metrics' in details and not evidence['in_scope']:
            diagnostic = 'Surface credit capped at 0.5 for failed case endpoints. See case_scope.'
        verification.check(name, CheckResult(scores[name], diagnostic, evidence), weight=weight)
    verification.check('case_scope', CheckResult(scores['case_scope'],
                       'Inclusive physical ranges and asymmetric main-bronchial endpoints',
                       details.get('case_scope', {'reason': details.get('reason')})))
    verification.aggregate('overall', inputs=list(WEIGHTS), weights=WEIGHTS)
    verification.stat('work_product_pass', details['work_product_pass'])
    verification.stat('work_product_points', details['work_product_points'])
    verification.stat('inventory_failures', sum(len(items) for items in details['inventory'].values()))
    verification.stat('reference_preflight_points', 100)
    verification.stat('independent_anchor_points', anchor_points)
    verification.stat('independent_anchor_work_product_points', anchor['work_product_points'])
    verification.stat('verify_seconds', audit['elapsed_seconds'])
    verification.write()


if __name__ == '__main__':
    main()
