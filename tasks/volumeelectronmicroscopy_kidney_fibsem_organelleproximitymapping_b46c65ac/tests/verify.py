import os
import subprocess
import time
from pathlib import Path

import nrrd
import numpy as np

from checks import CRITERIA, archive_safe, csv_valid, inventory, qc_valid, read_target, score_professional, segmentation_content_valid
from core import digest, load_json, provenance_valid, split_exchange, canonical_mito, stats, write_json
from errors import CandidateError, candidate_check

ROOT = Path(__file__).resolve().parent


def native_run(output, evidence):
    report = evidence / 'native.json'
    if report.exists():
        report.unlink()
    safe, safety_error = candidate_check(lambda: archive_safe(output / 'scene.mrb'))
    segmentation_ok, segmentation_error = candidate_check(lambda: segmentation_content_valid(output / 'final.seg.nrrd'))
    environment = dict(os.environ, VEM_OUTPUT=str(output), VEM_NATIVE_REPORT=str(report),
                       VEM_SAFE_MRB='1' if safe else '0', VEM_READABLE_SEGMENTATION='1' if segmentation_ok else '0')
    with (evidence / 'native.log').open('wb') as log:
        result = subprocess.run([
            'xvfb-run', '-a', '/opt/Slicer/Slicer', '--no-splash', '--no-main-window',
            '--disable-settings', '--ignore-slicerrc', '--python-script', str(ROOT / 'native.py'),
        ], env=environment, stdout=log, stderr=subprocess.STDOUT, timeout=240)
    if result.returncode != 0 or not report.is_file():
        with (evidence / 'native.log').open('rb') as log:
            log.seek(0, os.SEEK_END)
            log.seek(max(0, log.tell() - 8000))
            diagnostic = log.read().decode('utf-8', errors='replace')
        raise RuntimeError(f'Native verifier process failed ({result.returncode}); {diagnostic}')
    native = load_json(report)
    if not isinstance(native, dict) or native.get('healthy') is not True:
        raise RuntimeError('Native verifier failed its trusted source preflight')
    required = ['nifti', 'proximal_exchange', 'seg_nrrd']
    if safe:
        required.append('scene_loaded')
        if native.get('scene_loaded') is True:
            required.extend(('scene', 'embedded_proximity', 'table'))
    if (not isinstance(native.get('errors'), dict) or not isinstance(native.get('preflight'), dict)
            or not native['preflight'] or not all(value is True for value in native['preflight'].values())
            or any(type(native.get(key)) is not bool for key in required)):
        raise RuntimeError('Native verifier produced an incomplete or invalid report')
    if not safe:
        native['errors']['scene'] = safety_error or 'Unsafe or incomplete archive'
    if not segmentation_ok:
        native['errors']['seg_nrrd'] = segmentation_error
    return native


def evaluate(output, reference, raw, hashes, native_callback):
    scores = dict.fromkeys(CRITERIA, 0.0)
    evidence = {'inventory': inventory(output), 'errors': {}}
    if any(evidence['inventory'].values()):
        evidence['status'] = 'invalid_directory'
        return scores, evidence
    try:
        labels = read_target(output / 'final_labels.nii.gz', reference.shape)
    except CandidateError as error:
        evidence.update(status='invalid_target_or_grid', error=f'{type(error).__name__}: {error}')
        return scores, evidence
    professional, metrics = score_professional(labels, reference)
    scores.update(professional)
    rows, qc, _ = stats(labels, raw)
    native = native_callback(output)
    evidence['native'] = native
    evidence['metrics'] = metrics
    csv_ok, evidence['errors']['csv'] = candidate_check(lambda: csv_valid(output / 'measurements.csv', rows))
    qc_ok, evidence['errors']['qc'] = candidate_check(lambda: qc_valid(output / 'qc_report.json', qc))
    provenance_ok, evidence['errors']['provenance'] = candidate_check(
        lambda: provenance_valid(load_json(output / 'provenance.json'), hashes))
    scores.update({
        'R07_native_scene': float(bool(native.get('scene'))),
        'R08_editable_segmentation': float(bool(native.get('seg_nrrd'))),
        'R09_final_nifti': float(bool(native.get('nifti'))),
        'R10_proximity_nifti': float(bool(native.get('proximal_exchange'))),
        'R11_embedded_proximity': float(bool(native.get('embedded_proximity'))),
        'R12_embedded_table': float(bool(native.get('table') and csv_ok)),
        'R13_measurements_csv': float(csv_ok), 'R14_qc_json': float(qc_ok),
        'R15_provenance': float(provenance_ok),
    })
    total = sum(CRITERIA[key] * score for key, score in scores.items())
    evidence.update(status='scored', weighted_points=total, product_acceptance=(
        total >= 85 and metrics['er_dice'] >= .80 and metrics['er_boundary_agreement'] >= .85
        and metrics['mito_f1'] >= .80 and metrics['localized_macro'] >= .75
        and csv_ok and qc_ok and provenance_ok
        and all(native.get(key) for key in ('scene', 'seg_nrrd', 'nifti', 'proximal_exchange', 'embedded_proximity', 'table'))
    ))
    return scores, evidence


def verify_output(output, reference, raw, hashes, native_callback, evidence_dir):
    from ale_verify import CheckResult, Verification

    started = time.monotonic()
    scores, details = evaluate(output, reference, raw, hashes, native_callback)
    details['elapsed_seconds'] = time.monotonic() - started
    write_json(evidence_dir / 'checks.json', details)
    verification = Verification()
    for key, weight in CRITERIA.items():
        observations = {'inventory': details['inventory']}
        if key == 'R01_er_foreground_dice':
            observations['professional_metrics'] = details.get('metrics', {})
        if key == 'R07_native_scene':
            observations['native'] = details.get('native', {})
        if key in ('R13_measurements_csv', 'R14_qc_json', 'R15_provenance'):
            observations['errors'] = details.get('errors', {})
        if 'error' in details:
            observations['error'] = details['error']
        verification.check(key, CheckResult(scores[key], diagnostic=details['status'], raw_value=observations), weight=weight)
    verification.stat('elapsed_seconds', details['elapsed_seconds'])
    verification.stat('product_acceptance', bool(details.get('product_acceptance', False)))
    verification.aggregate('overall')
    verification.write()


def main():
    reference = np.load(ROOT / 'assets/reference_labels.npy', allow_pickle=False)
    assert digest(ROOT / 'assets/reference_labels.npy') == 'c3db9e554c11f579e8249d12fd57cb834c8cddbc7295e3b776484084b78936fa'
    raw, _ = nrrd.read(str(ROOT / 'assets/input/em_crop.nrrd'), index_order='C')
    assert reference.shape == raw.shape == (100, 100, 100) and raw.dtype == np.uint8
    er, mitochondria = split_exchange(reference)
    assert er.any() and mitochondria.any() and np.array_equal(mitochondria, canonical_mito(mitochondria))
    hashes = {name: digest(ROOT / 'assets/input' / name) for name in ('em_crop.nrrd', 'start.mrb')}
    evidence_dir = ROOT / 'evidence'
    evidence_dir.mkdir(exist_ok=True)
    verify_output(Path('/home/user/workspace/output'), reference, raw, hashes,
                  lambda output: native_run(output, evidence_dir), evidence_dir)


if __name__ == '__main__':
    main()
