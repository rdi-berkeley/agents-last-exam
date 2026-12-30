import json
import os
from pathlib import Path
import subprocess
import time
import traceback
import numpy as np

from checks import (WEIGHTS, FIELDS, PROFILE_FIELDS, archive_safe, csv_valid, depths, digest,
                    inventory, load_json, professional, provenance_valid, qc_valid, read_inputs,
                    read_target, segmentation_readable, statistics)
from candidate import CandidateInvalid, candidate_result
from protocol import validate_native_report


def attempt(action):
    return candidate_result(action)


def native_readback(output, inputs, labels, evidence, safe_scene, safe_segmentation):
    evidence.mkdir(parents=True, exist_ok=True)
    np.save(evidence / 'labels.npy', labels, allow_pickle=False)
    report = evidence / 'native.json'
    report.unlink(missing_ok=True)
    request = dict(output=str(output.resolve()), input=str(inputs.resolve()),
                   labels=str((evidence / 'labels.npy').resolve()), safe_scene=safe_scene,
                   safe_segmentation=safe_segmentation,
                   temporary=str((evidence / 'native-temp').resolve()), report=str(report.resolve()))
    request_path = evidence / 'request.json'
    request_path.write_text(json.dumps(request))
    environment = dict(os.environ, VEM_NATIVE_REQUEST=str(request_path.resolve()))
    with (evidence / 'native.log').open('wb') as log:
        result = subprocess.run(['slicer-headless', '--python-script', str(Path(__file__).with_name('native.py').resolve())],
                                env=environment, stdout=log, stderr=subprocess.STDOUT, timeout=240)
    if result.returncode or not report.is_file():
        log_path = evidence / 'native.log'
        with log_path.open('rb') as stream:
            stream.seek(max(0, log_path.stat().st_size - 6000))
            tail = stream.read().decode('utf-8', errors='replace')
        raise RuntimeError(f'Native reviewer failed, exit {result.returncode}: {tail}')
    try:
        result = load_json(report)
    except CandidateInvalid as error:
        raise RuntimeError('Malformed internal native report') from error
    return validate_native_report(result)


def evaluate(output, assets, evidence, native=native_readback):
    output, assets, evidence = Path(output), Path(assets), Path(evidence)
    evidence.mkdir(parents=True, exist_ok=True)
    scores = dict.fromkeys(WEIGHTS, 0.0)
    details = {'status': 'invalid_directory', 'errors': {}}
    try:
        details['inventory'] = inventory(output)
    except CandidateInvalid as error:
        details['errors']['inventory'] = str(error)
        return scores, details
    raw, domain = read_inputs(assets / 'input')
    reference = np.load(assets / 'reference_labels.npy', allow_pickle=False)
    assert reference.shape == domain.shape
    try:
        labels = read_target(output / 'final_labels.nii.gz', domain)
    except CandidateInvalid as error:
        details['status'] = 'invalid_target'
        details['errors']['target'] = str(error)
        return scores, details
    depth = depths(domain)
    quality, metrics = professional(labels, reference, domain, depth)
    scores.update(quality)
    measurements, profile, qc = statistics(labels, raw, domain, depth)
    hashes = {name: digest(assets / 'input' / name) for name in ('em_crop.nrrd', 'nuclear_domain.nrrd', 'start.mrb')}
    operations = {
        'csv': lambda: csv_valid(output / 'measurements.csv', measurements, FIELDS),
        'radial_profile': lambda: csv_valid(output / 'radial_profile.csv', profile, PROFILE_FIELDS),
        'qc': lambda: qc_valid(output / 'qc_report.json', qc),
        'provenance': lambda: provenance_valid(output / 'provenance.json', hashes),
    }
    for name, action in operations.items():
        okay, error = attempt(action)
        scores[name] = float(okay)
        if error:
            details['errors'][name] = error
    safe_scene, error = attempt(lambda: archive_safe(output / 'scene.mrb'))
    if error:
        details['errors']['scene_archive'] = error
    safe_segmentation, error = attempt(lambda: segmentation_readable(output / 'final.seg.nrrd'))
    if error:
        details['errors']['seg_nrrd'] = error
    native_result = validate_native_report(native(output, assets / 'input', labels, evidence,
                                                 safe_scene, safe_segmentation))
    for name in ('nifti', 'seg_nrrd', 'mrb_scene', 'mrb_table', 'embedded_radial_profile'):
        scores[name] = float(native_result[name])
    scores['mrb_table'] *= scores['csv']
    scores['embedded_radial_profile'] *= scores['radial_profile']
    total = sum(WEIGHTS[name] * score for name, score in scores.items())
    details.update(status='scored', metrics=metrics, native=native_result, points=total,
                   product_pass=bool(total >= 85 and metrics['heterochromatin_dice'] >= .72
                                     and metrics['euchromatin_dice'] >= .72 and metrics['shell_local_dice'] >= .65
                                     and all(scores[name] == 1 for name in (
                                         'mrb_scene', 'seg_nrrd', 'nifti', 'radial_profile', 'embedded_radial_profile'))))
    return scores, details


def write_results(scores, details):
    from ale_verify import CheckResult, Verification

    verification = Verification()
    for name, weight in WEIGHTS.items():
        diagnostic = details['errors'].get(name, details['status'])
        verification.check(name, CheckResult(scores[name], diagnostic=diagnostic,
                                             raw_value=details if name == 'mrb_scene' else None), weight=weight)
    verification.stat('elapsed_seconds', details['elapsed_seconds'])
    verification.stat('product_pass', float(details.get('product_pass', False)))
    verification.stat('points', details.get('points', 0.0))
    for name, value in details.get('metrics', {}).items():
        if isinstance(value, (int, float)):
            verification.stat(name, value)
    verification.aggregate('overall')
    verification.write()


def run_verification(output, assets, evidence):
    evidence = Path(evidence)
    started = time.monotonic()
    try:
        scores, details = evaluate(output, assets, evidence)
        details['elapsed_seconds'] = time.monotonic() - started
        (evidence / 'details.json').write_text(json.dumps(details, indent=2, allow_nan=False))
        write_results(scores, details)
    except Exception as error:
        failure = dict(status='verification_error', error_type=type(error).__name__,
                       message=str(error), traceback=traceback.format_exc()[-12000:])
        try:
            evidence.mkdir(parents=True, exist_ok=True)
            (evidence / 'failure.json').write_text(json.dumps(failure, indent=2))
        except OSError as report_error:
            error.add_note('Could not save failure diagnostic: ' + str(report_error))
        raise


def main():
    run_verification('/home/user/workspace/output', Path(__file__).parent / 'assets', Path('evidence'))


if __name__ == '__main__':
    main()
