import json
import os
import subprocess
import tempfile
import time
from pathlib import Path

from ale_verify import CheckResult, Verification

from audit import (CENSUS_HEADER, MEAS_HEADER, CandidateError, archive_safe, csv_valid,
                   digest, inventory, object_data, provenance_valid, read_labels,
                   read_raw, same_json, strict_json)
from professional import WEIGHTS, score_professional


def native_inspect(output, source, scratch):
    report = scratch / 'native.json'
    environment = dict(os.environ, VEM_OUTPUT=str(output), VEM_SOURCE=str(source),
                       VEM_REPORT=str(report), VEM_SAFE_SCENE='1' if archive_safe(output / 'scene.mrb') else '0',
                       TMPDIR=str(scratch), TMP=str(scratch), TEMP=str(scratch))
    with (scratch / 'native.log').open('w') as stream:
        subprocess.run(['xvfb-run', '-a', '/opt/slicer/Slicer', '--no-splash', '--no-main-window',
                        '--ignore-slicerrc', '--python-script', str(Path(__file__).with_name('native.py').resolve())],
                       env=environment, stdout=stream, stderr=subprocess.STDOUT, check=True, timeout=720)
    result = json.loads(report.read_text())
    if result['healthy'] is not True:
        raise RuntimeError('Native inspection did not finish')
    return result


def assess(output, source, reference_path, scratch, native_reader=native_inspect):
    reference = read_labels(reference_path)
    raw = read_raw(source / 'em_crop.nrrd')
    hashes = {name: digest(source / name) for name in ('em_crop.nrrd', 'starter_scene.mrb')}
    if hashes != {'em_crop.nrrd': 'b03b831e2d480fbd3f77f099faa8d4e737fd9b195c054fb0db37e6d9840e1343',
                  'starter_scene.mrb': 'a8d2cc81445fb8f8f8874d6169f2061238cd14124f2cf4ddc737f30218722f52'}:
        raise RuntimeError('Protected input identity mismatch')
    try:
        entries = inventory(output)
        candidate = read_labels(output / 'final_labels.nii.gz')
    except CandidateError as error:
        return {key: 0.0 for key in WEIGHTS}, {'status': 'invalid_candidate', 'reason': str(error)}, None
    ref_data = object_data(reference)
    cand_data = object_data(candidate, raw)
    scores, details = score_professional(reference, candidate, ref_data, cand_data)
    native = native_reader(output, source, scratch)
    measurements = csv_valid(output / 'measurements.csv', MEAS_HEADER, cand_data['measurements'])
    census = csv_valid(output / 'instance_census.csv', CENSUS_HEADER, cand_data['census'])
    try:
        qc = same_json(strict_json(output / 'qc_report.json'), cand_data['qc'])
    except CandidateError:
        qc = False
    methods = None
    try:
        provenance = strict_json(output / 'provenance.json')
        valid_provenance = provenance_valid(provenance, hashes, native['runtime'])
        if valid_provenance:
            methods = provenance['methods']
    except CandidateError:
        valid_provenance = False
    scores.update({'native_scene': float(native['scene']), 'seg_nrrd': float(native['seg_nrrd']),
                   'nifti': float(native['nifti']), 'measurements_csv': float(measurements),
                   'instance_census_csv': float(census), 'native_tables': float(measurements and census and native['tables']),
                   'qc_json': float(qc), 'provenance': float(valid_provenance)})
    details.update({'status': 'scored', 'files': entries, 'native': native, 'candidate_qc': cand_data['qc']})
    return scores, details, methods


def method_evidence(methods):
    count = len(methods)
    indices = sorted(set([0, count - 1, max(range(count), key=lambda index: len(methods[index]))]
                         + [round(index * (count - 1) / 12) for index in range(13)]))
    evidence = []
    for index in indices:
        text = methods[index]
        if len(text) <= 2400:
            evidence.append({'index': index, 'text': text})
        else:
            midpoint = len(text) // 2
            evidence.append({'index': index, 'length': len(text), 'start': text[:800],
                             'middle': text[midpoint - 400:midpoint + 400], 'end': text[-800:]})
    return {'total_methods': count, 'selection': 'all up to 13; otherwise deterministic spread plus longest, first and last',
            'methods': evidence}


def main():
    started = time.monotonic()
    stage = Path(__file__).parent.resolve()
    scratch = Path(tempfile.mkdtemp(prefix='audit-', dir=stage))
    verification = Verification()
    scores, detail, methods = assess(Path('/home/user/workspace/output'), Path('/home/user/workspace/input'),
                                     stage / 'assets/reference_labels.nii.gz', scratch)
    (scratch / 'audit.json').write_text(json.dumps(detail, indent=2), encoding='utf-8')
    for name, weight in WEIGHTS.items():
        if name == 'provenance' and methods is not None:
            evidence = scratch / 'methods.json'
            evidence.write_text(json.dumps(method_evidence(methods), ensure_ascii=False), encoding='utf-8')
            scores[name] = verification.judge('llm', name, weight=weight,
                               prompt='Assess only whether these provenance method descriptions convey concrete actions for producing or inspecting a 3D compartment census. Identity, runtime, hashes and geometry were checked separately. Accept any reasonable method and concise wording. Do not require manual work, particular tools, every task step, or independent proof of the described actions. Do not assess segmentation accuracy. A concrete action is substantive; generic claims such as done, success, or placeholder without actions are not. Evidence is deterministically sampled for very large lists: judge the substantive descriptions present, not the omitted size. Return yes or no.',
                               files=[str(evidence)], rubric={
                                   'yes': {'score': 1.0, 'description': 'Contains substantive descriptions of concrete relevant actions.'},
                                   'no': {'score': 0.0, 'description': 'Only placeholders, unrelated content, or unsupported generic completion claims.'}})
        else:
            evidence = None
            if name == 'instance_geometry':
                evidence = detail
            elif name in ('native_scene', 'seg_nrrd', 'nifti', 'native_tables') and 'native' in detail:
                evidence = detail['native']
            verification.check(name, CheckResult(scores[name], diagnostic=detail.get('reason', detail['status']),
                                                  raw_value=evidence), weight=weight)
    professional_points = sum(scores[name] * WEIGHTS[name] for name in list(WEIGHTS)[:5])
    verification.stat('professional_points', professional_points)
    verification.stat('typed_f1_macro', scores['class_identity'])
    verification.stat('instance_geometry_macro', scores['instance_geometry'])
    delivery_pass = all(scores[name] == 1 for name in list(WEIGHTS)[5:])
    total = sum(scores[name] * weight for name, weight in WEIGHTS.items())
    verification.stat('product_pass', int(total >= 90 and scores['class_identity'] >= .85
                                         and scores['instance_geometry'] >= .80 and delivery_pass))
    verification.stat('elapsed_seconds', time.monotonic() - started)
    verification.aggregate('overall')
    verification.write()


if __name__ == '__main__':
    main()
