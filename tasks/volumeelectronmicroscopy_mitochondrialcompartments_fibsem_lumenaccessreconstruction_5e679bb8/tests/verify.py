import gzip
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import nrrd
import numpy as np

sys.path.insert(0, '/home/user/workspace/helper')
from access_core import COMPONENTS, FINAL_FILES, MEASUREMENTS, SHAPE
from checks import (
    InvalidCandidate, access_matches, archive_safe, check_candidate, csv_valid, inventory, inventory_summary,
    json_valid, load_json, nrrd_embedded, provenance_valid, read_csv, read_nifti, require, sha256,
)
from geometry import derive
from methods import review_methods
from professional import score_professional

WEIGHTS = {
    'membrane_reconstruction': 15, 'lumen_reconstruction': 10,
    'source_class_foci_reconstruction': 10, 'eligible_focus_identity': 5,
    'observed_accessibility': 10, 'native_access_distance': 15, 'lattice_detour_field': 10,
    'native_scene': 5, 'editable_seg_nrrd': 3, 'native_nifti': 3, 'access_nifti': 3,
    'embedded_access': 2, 'measurements_csv': 2, 'components_csv': 2,
    'embedded_tables': 2, 'qc_json': 2, 'provenance': 1,
}


def native_run(stage, output, work, expected_access=None, safe_mrb=False, safe_nrrd=False):
    configuration = {
        'output': str(output), 'work': str(work), 'report': str(work / 'native.json'),
        'health_only': expected_access is None, 'expected_access': str(expected_access),
        'safe_mrb': safe_mrb, 'safe_nrrd': safe_nrrd,
    }
    configuration_path = work / 'native-config.json'
    configuration_path.write_text(json.dumps(configuration))
    with (work / 'native.log').open('wb') as log:
        try:
            subprocess.run([
                'xvfb-run', '-a', '/opt/slicer/Slicer', '--no-splash', '--no-main-window',
                '--ignore-slicerrc', '--disable-settings', '--disable-cli-modules',
                '--python-script', str(stage / 'native.py'),
            ], check=True, timeout=600, stdout=log, stderr=subprocess.STDOUT,
                env=dict(os.environ, VEM_NATIVE_CONFIG=str(configuration_path)))
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
            log.flush()
            detail = (work / 'native.log').read_text(errors='replace')
            raise RuntimeError('Native inspection failed; retained diagnostic tail:\n' + detail[-48000:]) from error
    report = json.loads((work / 'native.json').read_text())
    if report['healthy'] is not True:
        raise RuntimeError('Native initialization is not healthy')
    return report


def load_reference(path, metadata):
    with gzip.open(path, 'rb') as stream:
        original = stream.read()
    if len(original) != metadata['original_bytes'] or hashlib.sha256(original).hexdigest() != metadata['original_sha256']:
        raise RuntimeError('Protected reference original bytes changed: ' + str(path))
    import io
    return np.load(io.BytesIO(original), allow_pickle=False)


def score_summary(scores, metrics):
    professional = sum(scores[name] * WEIGHTS[name] for name in tuple(WEIGHTS)[:7])
    delivery = sum(scores[name] * WEIGHTS[name] for name in tuple(WEIGHTS)[7:])
    return {
        'professional_points': professional, 'delivery_points': delivery,
        'product_pass': bool(
            professional + delivery >= 90 and delivery == 25 and metrics['membrane_dice'] >= .90
            and metrics['lumen_dice'] >= .95 and metrics['foci_dice'] >= .80
            and metrics['access_balanced_accuracy'] is not None and metrics['access_balanced_accuracy'] >= .98
            and metrics['distance_within_4nm_fraction'] is not None and metrics['distance_within_4nm_fraction'] >= .90
        ),
    }


def evaluate(output, stage, workspace, work, runtime_path, executable, native_runner=native_run, *, methods_reviewer):
    started = time.monotonic()
    work.mkdir(parents=True, exist_ok=True)
    input_hashes = json.loads((stage / 'input_manifest.json').read_text())
    references = json.loads((stage / 'reference_manifest.json').read_text())
    for name, digest in input_hashes.items():
        if sha256(workspace / 'input' / name) != digest:
            raise RuntimeError('Protected input hash mismatch: ' + name)
    for name, metadata in references.items():
        if sha256(stage / 'assets' / (name + '.gz')) != metadata['packed_sha256']:
            raise RuntimeError('Protected reference hash mismatch: ' + name)
    software = json.loads(runtime_path.read_text())
    evidence = {'inventory': inventory(output), 'metrics': {}, 'diagnostics': {}, 'status': 'scored'}
    scores = dict.fromkeys(WEIGHTS, 0.)
    if any(evidence['inventory'][key] for key in ('missing', 'unexpected', 'invalid')):
        evidence['native'] = native_runner(stage, output, work)
        evidence['status'] = 'invalid_directory'
        evidence['elapsed_seconds'] = time.monotonic() - started
        return scores, evidence
    domain, _ = nrrd.read(str(workspace / 'input/mitochondria_domain.nrrd'), index_order='C')
    gray, _ = nrrd.read(str(workspace / 'input/em_crop.nrrd'), index_order='C')
    if domain.shape != SHAPE or gray.shape != SHAPE or domain.dtype != np.uint8 or gray.dtype != np.uint8:
        raise RuntimeError('Protected native source/domain shape or type is wrong')
    try:
        labels = read_nifti(output / 'final_labels.nii.gz', 'labels')
        stored_access = read_nifti(output / 'lumen_access.nii.gz', 'access')
        require(np.array_equal(labels > 0, domain > 0), 'Final masks do not partition the immutable domain')
    except InvalidCandidate as error:
        evidence['native'] = native_runner(stage, output, work)
        evidence['status'] = 'invalid_target_or_grid'
        evidence['diagnostics']['gate'] = str(error)
        evidence['elapsed_seconds'] = time.monotonic() - started
        return scores, evidence
    access, detour, measurements, components, qc = derive(labels, gray, work / 'bfs', executable)
    evidence['computed_summary'] = {
        'measurements': measurements, 'component_rows': len(components),
        'access_statistics': qc['access_statistics'], 'focus_rows': len(qc['focus_diagnostics']),
        'software': software,
    }
    reference_labels = load_reference(stage / 'assets/reference_labels.npy.gz', references['reference_labels.npy'])
    reference_access = load_reference(stage / 'assets/reference_access.npy.gz', references['reference_access.npy'])
    reference_detour = load_reference(stage / 'assets/reference_detour.npy.gz', references['reference_detour.npy'])
    points, metrics = score_professional(labels, reference_labels, access, detour, reference_access, reference_detour)
    evidence['metrics'] = metrics
    for name, value in points.items():
        scores[name] = value / WEIGHTS[name]
    del reference_labels, reference_access, reference_detour, detour
    expected_path = work / 'expected_access.npy'
    np.save(expected_path, access)
    safe_mrb, mrb_error = check_candidate(lambda: archive_safe(output / 'scene.mrb'))
    safe_nrrd, nrrd_error = check_candidate(lambda: nrrd_embedded(output / 'final.seg.nrrd'))
    evidence['diagnostics'].update({'mrb_preflight': mrb_error, 'nrrd_preflight': nrrd_error})
    report = native_runner(stage, output, work, expected_path, safe_mrb, safe_nrrd)
    evidence['native'] = report
    for name in ('native_scene', 'editable_seg_nrrd', 'native_nifti', 'access_nifti', 'embedded_access', 'embedded_tables'):
        scores[name] = float(report['checks'][name])
        if not scores[name]:
            evidence['diagnostics'][name] = report['errors'][name]
    checks = {
        'measurements_csv': lambda: csv_valid(read_csv(output / 'measurements.csv', MEASUREMENTS), measurements, 'measurements'),
        'components_csv': lambda: csv_valid(read_csv(output / 'access_components.csv', COMPONENTS), components, 'components'),
        'qc_json': lambda: json_valid(load_json(output / 'qc_report.json'), qc),
        'provenance': lambda: provenance_valid(load_json(output / 'provenance.json'), software, input_hashes),
    }
    for name, action in checks.items():
        passed, reason = check_candidate(action)
        scores[name] = float(passed)
        if not passed:
            evidence['diagnostics'][name] = reason
    if scores['provenance']:
        observations = {
            'native_shape_zyx': list(SHAPE), 'pitch_nm': 2,
            'unchanged_domain_partition': True,
            'computed_summary': evidence['computed_summary'],
        }
        scores['provenance'] = methods_reviewer(
            load_json(output / 'provenance.json')['methods'], observations, work,
        )
        if scores['provenance'] not in (0., 1.):
            raise RuntimeError('Methods reviewer must return a binary rubric score')
        evidence['methods_review'] = {
            'score': scores['provenance'], 'evidence': 'methods-evidence.json',
            'scope': 'Delivered account completeness and observable consistency only; no process audit.',
        }
    if not access_matches(stored_access, access):
        scores['access_nifti'] = 0.
        evidence['diagnostics']['access_nifti'] = 'Submitted field differs from independent six-face BFS'
    evidence.update(score_summary(scores, metrics))
    evidence['artifact_sha256'] = {name: sha256(output / name) for name in FINAL_FILES}
    evidence['elapsed_seconds'] = time.monotonic() - started
    expected_path.unlink()
    return scores, evidence


def main():
    from ale_verify import CheckResult, Verification
    stage = Path(__file__).resolve().parent
    work = stage / 'evidence'
    verification = Verification()
    scores, evidence = evaluate(
        Path('/home/user/workspace/output'), stage, Path('/home/user/workspace'), work,
        Path('/opt/vem/runtime.json'), stage / 'bfs',
        methods_reviewer=lambda methods, observations, destination: review_methods(
            verification, methods, observations, destination,
        ),
    )
    (work / 'audit.json').write_text(json.dumps(evidence, indent=2, allow_nan=False) + '\n')
    for name, weight in WEIGHTS.items():
        if name == 'provenance' and 'methods_review' in evidence:
            continue
        diagnostic = evidence['diagnostics'].get(name, evidence['status'])
        verification.check(name, CheckResult(scores[name], diagnostic, {
            'weight_points': weight, 'status': evidence['status'],
            'input_and_reference_integrity': 'passed',
            'inventory': inventory_summary(evidence['inventory']),
            'metrics': evidence['metrics'] if name in tuple(WEIGHTS)[:7] else {},
            'native_report': evidence.get('native', {}),
            'computed_summary': evidence.get('computed_summary', {}) if name in ('measurements_csv', 'components_csv', 'qc_json', 'provenance') else {},
            'artifact_sha256': evidence.get('artifact_sha256', {}),
        }), weight=weight)
    for name, value in evidence['metrics'].items():
        if value is not None:
            verification.stat(name, value)
    verification.stat('professional_points', evidence.get('professional_points', 0.))
    verification.stat('delivery_points', evidence.get('delivery_points', 0.))
    verification.stat('product_pass', int(evidence.get('product_pass', False)))
    verification.stat('verify_elapsed_seconds', evidence['elapsed_seconds'])
    verification.aggregate('overall')
    verification.write()


if __name__ == '__main__':
    main()
