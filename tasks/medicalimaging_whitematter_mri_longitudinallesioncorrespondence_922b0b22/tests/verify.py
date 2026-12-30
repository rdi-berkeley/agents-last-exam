import json
import os
from pathlib import Path
import stat
import subprocess
import time

import nibabel as nib
import numpy as np

from contract import FILES, VERSION, VOLUME_FILES, WEIGHTS
from geometry import InvalidCandidate, load_labels, professional_scores, sha
from method_review import judge_method, method_evidence
from reports import correspondence_agreement, validate_reports
from reference_basis import verify_reference_basis
from scoring import METRIC_THRESHOLDS, acceptance_band_score


def inventory(folder):
    try:
        info = folder.lstat()
    except FileNotFoundError:
        return {'missing_directory': True}
    if not stat.S_ISDIR(info.st_mode):
        return {'invalid_directory': True}
    entries = {entry.name: entry.lstat() for entry in folder.iterdir()}
    invalid = [name for name in set(FILES) & entries.keys() if not stat.S_ISREG(entries[name].st_mode)
               or entries[name].st_size == 0 or entries[name].st_nlink != 1]
    return {'missing': sorted(set(FILES) - entries.keys()), 'unexpected': sorted(entries.keys() - set(FILES)),
            'invalid': sorted(invalid)}


def native_check(folder, inputs, records):
    records.mkdir(parents=True, exist_ok=False)
    receipt = records / 'native.json'
    environment = dict(os.environ, MEDSEG_INPUTS=str(inputs), MEDSEG_SUBMISSION=str(folder),
                       MEDSEG_NATIVE_OUT=str(receipt), QTWEBENGINE_DISABLE_SANDBOX='1',
                       LIBGL_ALWAYS_SOFTWARE='1', OMP_NUM_THREADS='2', OPENBLAS_NUM_THREADS='2')
    command = ['xvfb-run', '-a', '-s', '-screen 0 1280x1024x24', '/opt/slicer/Slicer', '--no-splash',
               '--no-main-window', '--disable-settings', '--ignore-slicerrc', '--python-script',
               str(Path(__file__).with_name('native.py').resolve())]
    with (records / 'slicer.log').open('wb') as stream:
        process = subprocess.run(command, env=environment, stdout=stream, stderr=subprocess.STDOUT, timeout=600)
    if not receipt.is_file():
        raise RuntimeError(f'Native Slicer inspection exited {process.returncode} without a receipt: {records}')
    result = json.loads(receipt.read_text())
    if result['status'] != 'complete' or process.returncode != 0:
        raise RuntimeError(f'Native inspection failed: {result}; process return code {process.returncode}')
    native_files = ('scene.mrb', 'final.seg.nrrd', 'final_labels.nii.gz', 'measurements.csv', 'lesion_correspondence.csv')
    if result['slicer_version'] != VERSION or result['input_sha256'] != {name: sha(inputs / name) for name in VOLUME_FILES}:
        raise RuntimeError('Native inspection is not bound to the installed application and source bytes')
    if result['sha256'] != {name: sha(folder / name) for name in native_files}:
        raise RuntimeError('Native inspection is not bound to the delivered bytes')
    return result['checks']


def research_points(scores, metrics):
    return sum((acceptance_band_score(name, metrics[name]) if name in METRIC_THRESHOLDS else scores[name]) * weight
               for name, weight in WEIGHTS.items())


def research_acceptance(scores, metrics, minimum_size, labels_present):
    total = research_points(scores, metrics)
    return (total >= 85 and minimum_size and labels_present
            and all(scores[name] == 1 for name in ('grid', 'scene', 'editable_seg', 'reports'))
            and metrics['baseline_dice'] >= 0.85 and metrics['followup_dice'] >= 0.85
            and metrics['temporal_links'] >= 0.80 and metrics['temporal_isolates'] >= 0.80)


def component_size_summary(quantification):
    volumes = [row['volume_mm3'] for visit in quantification['components'] for row in visit]
    if not all(np.isfinite(volume) and volume > 0 for volume in volumes):
        raise ValueError('Invalid internal component volume')
    compliant = sum(volume >= 15.0 for volume in volumes)
    return {'total': len(volumes), 'compliant': compliant,
            'score': compliant / len(volumes) if volumes else 0.0}


def evaluate(folder, inputs, reference, basis, native_runner, method_runner):
    scores = {name: 0.0 for name in WEIGHTS}
    details = {'inventory': inventory(folder)}
    if any(details['inventory'].values()):
        return scores, False, details
    try:
        labels = load_labels(folder / 'final_labels.nii.gz', basis)
    except InvalidCandidate as error:
        details['grid_error'] = str(error)
        return scores, False, details
    if not labels.any():
        details['empty'] = True
        return scores, False, details
    professional, metrics, quantification = professional_scores(labels, reference, basis.affine)
    scores.update(professional)
    agreement = correspondence_agreement(folder / 'lesion_correspondence.csv', quantification)
    details['correspondence_agreement'] = agreement
    for name, fraction in agreement.items():
        # Apply row agreement after the quality band so saturation cannot hide omissions.
        scores[name] *= fraction
    native = native_runner(folder, inputs)
    scene_keys = ('all_sources_equal', 'initial_empty', 'scene_mask_equal', 'measurement_table_equal',
                  'correspondence_table_equal', 'self_contained')
    scores.update(grid=1.0, scene=float(all(native[key] is True for key in scene_keys)),
                  editable_seg=float(native['standalone_mask_equal'] is True),
                  reports=float(validate_reports(folder, labels, quantification, inputs)))
    if scores['reports'] == 1.0:
        scores['reports'] = method_runner(method_evidence(folder, quantification, native))
        if scores['reports'] not in (0.0, 1.0):
            raise ValueError('Method verdict must be a finite binary score')
        details['method_reviewed'] = True
    size_summary = component_size_summary(quantification)
    minimum_size = size_summary['score'] == 1.0
    labels_present = all(np.any(labels == code) for code in (1, 2, 3))
    accepted = research_acceptance(scores, metrics, minimum_size, labels_present)
    details.update(metrics=metrics, native=native, minimum_component_size_met=minimum_size,
                   component_size=size_summary,
                   research_acceptance_points=research_points(scores, metrics),
                   all_classes_present=labels_present,
                   points={name: scores[name] * weight for name, weight in WEIGHTS.items()})
    return scores, bool(accepted), details


def preflight(inputs, assets):
    manifest = json.loads((assets / 'integrity.json').read_text())
    for name, expected in manifest['inputs'].items():
        if sha(inputs / name) != expected:
            raise RuntimeError(f'Evaluator input integrity failure: {name}')
    for name, expected in manifest['reference'].items():
        if sha(assets / 'reference' / name) != expected:
            raise RuntimeError(f'Protected reference integrity failure: {name}')
    basis = nib.load(inputs / VOLUME_FILES[0])
    reference = load_labels(assets / 'reference/final_labels.nii.gz', basis)
    if not all(np.any(reference == code) for code in (1, 2, 3)):
        raise RuntimeError('Protected reference is missing a foreground class')
    verify_reference_basis(assets, basis, reference)
    if not Path('/opt/slicer/Slicer').is_file():
        raise RuntimeError('Native Slicer executable is missing')
    return reference, basis


def record_results(verification, scores, accepted, details):
    from ale_verify import CheckResult

    for name, weight in WEIGHTS.items():
        if name == 'reports' and details.get('method_reviewed'):
            continue
        diagnostic = details
        if details.get('metrics'):
            diagnostic = {'metric': details['metrics'].get(name), 'score': scores[name]}
            if name in ('scene', 'editable_seg'):
                diagnostic = details['native']
            elif name in details['correspondence_agreement']:
                diagnostic['correspondence_agreement'] = details['correspondence_agreement'][name]
        verification.check(name, CheckResult(scores[name], diagnostic=json.dumps(diagnostic),
                                              raw_value=details.get('metrics', {}).get(name)), weight=weight)
    verification.check('research_acceptance', CheckResult(float(accepted), diagnostic=json.dumps({
        'minimum_component_size_met': details.get('minimum_component_size_met'),
        'all_classes_present': details.get('all_classes_present'), 'accepted': accepted})))
    rubric_score = sum(scores[name] * weight for name, weight in WEIGHTS.items()) / sum(WEIGHTS.values())
    size_summary = details.get('component_size', {'total': 0, 'compliant': 0, 'score': 0.0})
    size_score = size_summary['score']
    if not all(np.isfinite(value) and 0.0 <= value <= 1.0 for value in (rubric_score, size_score)):
        raise ValueError('Invalid internal aggregate score')
    verification.aggregate('rubric_score', inputs=list(WEIGHTS))
    verification.check('component_size_compliance', CheckResult(size_score, diagnostic=json.dumps(size_summary)))
    verification.check('size_adjusted_score', CheckResult(rubric_score * size_score, diagnostic=json.dumps({
        'rule': 'weighted quality rubric score multiplied by fraction of visit components at least 15.0 mm3',
        'rubric_score': rubric_score, 'component_size_compliance': size_score})))
    verification.aggregate('overall', inputs=['size_adjusted_score'])


def main():
    from ale_verify import Verification

    started = time.monotonic()
    root = Path(__file__).resolve().parent
    inputs = Path('/home/user/workspace/input')
    reference, basis = preflight(inputs, root / 'assets')
    records = root / 'inspection'
    verification = Verification()
    scores, accepted, details = evaluate(Path('/home/user/workspace/output'), inputs, reference, basis,
                                        lambda folder, sources: native_check(folder, sources, records),
                                        lambda evidence: judge_method(verification, evidence, root / 'method-review'))
    (root / 'audit.json').write_text(json.dumps(details, indent=2, allow_nan=False) + '\n')
    record_results(verification, scores, accepted, details)
    verification.stat('elapsed_seconds', time.monotonic() - started)
    verification.write()


if __name__ == '__main__':
    main()
