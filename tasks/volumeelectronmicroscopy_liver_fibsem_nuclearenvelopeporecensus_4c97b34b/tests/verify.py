import json
import os
from pathlib import Path
import subprocess
import time

import nrrd
import numpy as np

from formats import preflight
from scoring import (
    CandidateContentError, WEIGHTS, checked, csv_valid, inventory, provenance_valid, qc_valid,
    read_json, read_target, score_professional,
)
from vem_core import digest, stats


def native_reports(outputs, source, evidence, slicer='/opt/slicer/Slicer'):
    evidence.mkdir(parents=True, exist_ok=True)
    temporary = evidence / 'native-temp'
    temporary.mkdir(exist_ok=True)
    report = evidence / 'native.json'
    job = evidence / 'native-job.json'
    job.write_text(json.dumps({'outputs': [str(path.resolve()) for path in outputs],
                              'preflight': [preflight(path) for path in outputs],
                              'input': str(source.resolve()), 'report': str(report.resolve())}))
    environment = dict(os.environ, VEM_NATIVE_JOB=str(job.resolve()), TMPDIR=str(temporary.resolve()),
                       TEMP=str(temporary.resolve()), TMP=str(temporary.resolve()),
                       OMP_NUM_THREADS='1', OPENBLAS_NUM_THREADS='1', ITK_GLOBAL_DEFAULT_NUMBER_OF_THREADS='2')
    with (evidence / 'native.log').open('wb') as log:
        result = subprocess.run([
            'xvfb-run', '-a', slicer, '--no-splash', '--no-main-window', '--disable-settings',
            '--ignore-slicerrc', '--python-script', str(Path(__file__).with_name('native.py').resolve()),
        ], env=environment, stdout=log, stderr=subprocess.STDOUT, timeout=540)
    if result.returncode or not report.is_file():
        raise RuntimeError(f'Native verification failed: exit {result.returncode}; see {evidence}/native.log')
    data = read_json(report)
    if data.get('healthy') is not True or len(data.get('outputs', [])) != len(outputs):
        raise RuntimeError('Incomplete native readback evidence')
    return data


def evaluate(output, source, reference_dir, reference_labels, evidence, native=native_reports):
    scores = {key: 0.0 for key in WEIGHTS}
    valid_inventory, diagnostic = inventory(output)
    details = {'inventory': diagnostic}
    if not valid_inventory:
        return scores, details
    try:
        labels = read_target(output / 'final_labels.nii.gz')
    except CandidateContentError as error:
        details['invalid_target'] = str(error)
        return scores, details
    frozen = np.load(reference_labels, allow_pickle=False)
    assert np.array_equal(frozen, read_target(reference_dir / 'final_labels.nii.gz')), 'Frozen reference mismatch'
    raw, _ = nrrd.read(str(source / 'em_crop.nrrd'), index_order='C')
    assert raw.shape == (200, 200, 200) and raw.dtype == np.uint8
    hashes = {name: digest(source / name) for name in ('em_crop.nrrd', 'start.mrb')}
    assert hashes == read_json(source / 'manifest.json')['input_sha256'], 'Input preflight failed'
    rows, qc, _ = stats(labels, raw)
    native_evidence = native([reference_dir, output], source, evidence)
    reference_native, candidate_native = native_evidence['outputs']
    for key in ('scene', 'nifti', 'seg_nrrd', 'markups_exchange', 'embedded_markups', 'table'):
        if not reference_native.get(key):
            raise RuntimeError(f'Frozen reference native preflight failed ({key}): {reference_native}')
    reference_rows, reference_qc, _ = stats(frozen, raw)
    assert csv_valid(reference_dir / 'measurements.csv', reference_rows), 'Reference CSV defect'
    assert qc_valid(read_json(reference_dir / 'qc_report.json'), reference_qc), 'Reference QC defect'
    professional, metrics = score_professional(labels, frozen)
    scores.update(professional)
    checks = {
        'csv': lambda: csv_valid(output / 'measurements.csv', rows),
        'qc': lambda: qc_valid(read_json(output / 'qc_report.json'), qc),
        'provenance': lambda: provenance_valid(read_json(output / 'provenance.json'), hashes, native_evidence['runtime']),
    }
    details['errors'] = {}
    for key, operation in checks.items():
        passed, reason = checked(operation)
        scores[key] = float(passed)
        if reason:
            details['errors'][key] = reason
    for reward, native_key in (
        ('mrb_scene', 'scene'), ('seg_nrrd', 'seg_nrrd'), ('nifti', 'nifti'),
        ('markups_exchange', 'markups_exchange'), ('embedded_markups', 'embedded_markups'),
    ):
        scores[reward] = float(bool(candidate_native.get(native_key)))
    scores['mrb_table'] = float(bool(candidate_native.get('table')) and bool(scores['csv']))
    details.update(metrics=metrics, native=candidate_native, runtime=native_evidence['runtime'])
    total = sum(scores[key] * weight for key, weight in WEIGHTS.items())
    details['total_points'] = total
    details['product_pass'] = bool(
        total >= 85 and metrics['envelope_dice'] >= .82 and metrics['surface_agreement_8nm'] >= .87
        and metrics['pore_f1'] >= .80 and all(scores[key] for key in
            ('mrb_scene', 'seg_nrrd', 'nifti', 'markups_exchange', 'embedded_markups')))
    return scores, details


def main():
    from ale_verify import CheckResult, Verification

    started = time.monotonic()
    scores, details = evaluate(
        Path('/home/user/workspace/output'), Path('/home/user/workspace/input'),
        Path('assets/reference'), Path('assets/reference_labels.npy'), Path('evidence'),
    )
    elapsed = time.monotonic() - started
    Path('evidence').mkdir(exist_ok=True)
    Path('evidence/details.json').write_text(json.dumps(details, indent=2, allow_nan=False))
    verification = Verification()
    for key, weight in WEIGHTS.items():
        observation = {'points': scores[key] * weight}
        if key == 'envelope_foreground':
            observation['details'] = details
        verification.check(key, CheckResult(scores[key], diagnostic=json.dumps(details.get('errors', {})),
                                            raw_value=observation), weight=weight)
    verification.stat('verification_seconds', elapsed)
    verification.stat('total_points', sum(scores[key] * weight for key, weight in WEIGHTS.items()))
    verification.aggregate('overall')
    verification.write()


if __name__ == '__main__':
    main()
