from decimal import Decimal
import hashlib
from itertools import groupby
import importlib.util
import json
from pathlib import Path
import time
from types import FunctionType

from equivalence import apply_aliases, assign_equivalences, equivalent_alignment, plan_equivalences
from observations import CandidateError, decode_frames, inspect_observations, ordinary_path, read_candidate
from pairing import reference_windows, score_primary, timing_checks
from semantics import capture_decoder, plan_evidence, write_evidence
from source_timing import resolve_source_timing


CASE_IDS = ('video_01', 'video_02', 'video_03')
DETAIL_LIMIT = 96
PRIVATE = Path(__file__).resolve().parent / 'assets/evaluation'


def load_case(case_id):
    folder = PRIVATE / 'cases' / case_id
    spec = importlib.util.spec_from_file_location('supplied_' + case_id, folder / 'grade.py')
    grader = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(grader)
    read = lambda name: json.loads((folder / name).read_text())
    reference = read('reference/ground_truth.json')
    manifest, rubric = read('task/input/manifest.json'), read('rubric.json')
    policy = grader.load_policy(folder, reference)
    return grader, reference_windows(reference, manifest, rubric), manifest, rubric, policy


def spread_sample(values, limit=DETAIL_LIMIT):
    values = sorted(set(values))
    if len(values) <= limit:
        return values
    if limit == 1:
        return values[:1]
    return [values[index * (len(values) - 1) // (limit - 1)] for index in range(limit)]


def canonical_predictions(data, manifest, grader):
    # Run the supplied canonicalizer on consecutive runs. Only click runs
    # need decimal arithmetic: e.g. 2.45 - 2.0 in binary exceeds 0.45.
    # Preserve the supplied float arithmetic for typing and scroll gaps.
    steps = data['steps']
    active = ((index, step) for index, step in enumerate(steps) if not any(
        interval['start'] <= step['timestamp'] <= interval['end']
        for interval in manifest['ignored_intervals']))
    predictions = []
    for clicks, run in groupby(active, key=lambda pair: pair[1]['action']['type'] == 'click'):
        indices, rows = zip(*run)
        if clicks:
            rows = [{**row, 'timestamp': Decimal(str(row['timestamp'])),
                     'end_timestamp': Decimal(str(row['end_timestamp']))} for row in rows]
        for step in grader.canonicalize(rows, []):
            sources = [indices[index] for index in step['_source_indices']]
            step['_source_indices'] = sources
            step['_canonical_index'] = len(predictions)
            if clicks:
                step['timestamp'] = steps[sources[0]]['timestamp']
                step['end_timestamp'] = max(steps[index]['end_timestamp'] for index in sources)
            predictions.append(step)
    return predictions


def pair_metrics(data, predictions, source_checks):
    # Split clicks share one compliance vote. Both PNG and timing checks
    # must pass. Keep all other raw rows, including ignored rows, as before.
    pairs = [check['valid_pair'] for check in source_checks]
    for step in predictions:
        sources = step['_source_indices']
        if len(sources) == 2 and data['steps'][sources[0]]['action']['type'] == 'click':
            first, second = sources
            pairs[first] = pairs[first] and pairs[second]
            pairs[second] = None
    count = sum(value is not None for value in pairs)
    compliant = sum(bool(value) for value in pairs)
    return {'compliant_pairs': compliant, 'evaluated_pairs': count,
            'pair_compliance': compliant / count if count else 0.0}


def score_actions(data, case_id, present=None, reference=None):
    grader, default_reference, manifest, rubric, policy = load_case(case_id)
    reference = reference if reference is not None else default_reference
    predictions = canonical_predictions(data, manifest, grader)
    checks = [{'valid_source_frame': all(present[source] for source in step['_source_indices'])
               if present is not None else True} for step in predictions]
    action = score_primary(predictions, reference['steps'], rubric, None, policy, grader)
    window = score_primary(predictions, reference['steps'], rubric, checks, policy, grader)
    strict = grader.metrics(predictions, reference['steps'], grader.align(predictions, reference['steps'], rubric, None, True))
    return predictions, action, window, strict


def lexical_observation_path(root, value):
    if not isinstance(value, str) or not value or len(value) > 250 or '\x00' in value:
        raise ValueError('observation must be a nonempty relative PNG path')
    relative = Path(value)
    if (relative.is_absolute() or '..' in relative.parts or relative.suffix != '.png'
            or len(relative.parts) < 2 or relative.parts[0] != 'observations'):
        raise ValueError('observation must be a relative observations/*.png path without ..')
    return root / relative


def parse_submission(content):
    def unique_pairs(items):
        result = {}
        for name, value in items:
            if name in result:
                raise ValueError(f'duplicate JSON key: {name}')
            result[name] = value
        return result

    def invalid_constant(value):
        raise ValueError(f'non-finite number: {value}')

    return json.loads(content.decode('utf-8'), object_pairs_hook=unique_pairs, parse_constant=invalid_constant)


def grade_case(case_id, task_root, decoder=decode_frames, semantic_directory=None, verification=None):
    started = time.monotonic()
    case = task_root / 'cases' / case_id
    output = case / 'output'
    relative = Path('cases') / case_id / 'output/trajectory.json'
    if not ordinary_path(task_root, relative):
        return {'status': 'missing_or_invalid_submission', 'score': 0.0}, None
    grader, reference, manifest, rubric, policy = load_case(case_id)
    try:
        content = read_candidate(task_root, relative, 20_000_000)
    except CandidateError as error:
        return {'status': 'invalid_submission', 'score': 0.0, 'errors': [str(error)]}, None
    try:
        data = parse_submission(content)
        json.dumps(data, ensure_ascii=False).encode('utf-8')
        pure_validate = FunctionType(grader.validate.__code__,
            {**grader.validate.__globals__, 'observation_path': lexical_observation_path})
        errors = pure_validate(data, output, manifest, check_images=False)
    except (ValueError, TypeError, RecursionError, OverflowError) as error:
        errors = [str(error)]
    if errors:
        return {'status': 'invalid_submission', 'score': 0.0, 'errors': errors[:50]}, None
    source_checks = []
    semantic_plan = None
    observed_timing = {}
    if data['steps']:
        video = case / 'input/tutorial.mp4'
        with video.open('rb') as stream:
            if hashlib.file_digest(stream, 'sha256').hexdigest() != manifest['sha256']:
                raise ValueError(f'Verifier source checksum mismatch: {case_id}')
        if verification is None or semantic_directory is None:
            raise ValueError('Full grading requires explicit source-evidence verification and directory')
        observed_timing = resolve_source_timing(verification, case_id, video, reference, manifest,
                                               rubric, policy, semantic_directory / 'source-timing')
        reference = reference_windows(reference, manifest, rubric, observed_timing)
    predictions, action, window, strict = score_actions(data, case_id, reference=reference)
    if data['steps']:
        if semantic_directory is not None:
            annotation_rules = (case / 'input/annotation_rules.txt').read_text()
            semantic_plan = plan_evidence(predictions, reference, manifest, rubric, grader.compatible, policy, annotation_rules)
            semantic_plan.update(plan_equivalences(predictions, reference, manifest, rubric, grader, annotation_rules))
            decoder = capture_decoder(decoder, semantic_plan, semantic_directory)
        source_checks = inspect_observations(data, output, video, manifest, rubric, decoder)
    checks = [{'valid_source_frame': all(source_checks[source]['valid_source_frame']
                                        for source in step['_source_indices'])} for step in predictions]
    joint = score_primary(predictions, reference['steps'], rubric, checks, policy, grader)
    windows = timing_checks(data, predictions, reference, manifest, rubric, grader.compatible, source_checks)
    for source, timing in zip(source_checks, windows):
        source.update(timing)
        source['valid_pair'] = source['valid_source_frame'] and source['valid_pre_action_window']
    authenticity = sum(check['valid_source_frame'] for check in source_checks) / len(source_checks) if source_checks else 0.0
    report = {
        'status': 'graded', 'score': joint['f1'],
        'core_action_only': action, 'core_action_and_window': window,
        'core_joint': joint,
        'strict_full_event_action_only': strict,
        'authenticity_fraction': authenticity,
        **pair_metrics(data, predictions, source_checks),
        'invalid_pre_action_windows': sum(not check['valid_pre_action_window'] for check in source_checks),
        'source_frame_checks': source_checks,
        'raw_predicted_steps': len(data['steps']),
        'canonical_predicted_steps': len(predictions),
        'missing_or_invalid_observation_files': sum(not check['valid_source_frame'] for check in source_checks),
        'validated_raw_observations': len(source_checks),
        'source_frame_count': len({step['observation_frame'] for step in data['steps']}),
        'image_rule': 'Every raw observation checked; all merged constituents gate their canonical match',
        'pair_rule': 'Every submitted pair requires an authentic source PNG in its applicable pre-action window, including diagnostic and ignored rows. A split double click counts once and requires both rows',
        'elapsed_seconds': time.monotonic() - started,
        'reference_sha256': policy['reference_sha256'],
        'source_timing': observed_timing,
    }
    if semantic_plan is not None:
        report['semantic_evidence'] = write_evidence(semantic_plan, semantic_directory)
    return report, data


def reconcile_case(case_id, report, data, decisions):
    report['cross_type_decisions'] = decisions
    if not any(decision['accepted'] for decision in decisions):
        decisions[:] = assign_equivalences(decisions)
        return
    grader, reference, manifest, rubric, policy = load_case(case_id)
    reference = reference_windows(reference, manifest, rubric, report['source_timing'])
    predictions = canonical_predictions(data, manifest, grader)
    checks = [{'valid_source_frame': all(report['source_frame_checks'][source]['valid_source_frame']
                                        for source in step['_source_indices'])} for step in predictions]
    by_id = {step['id']: step for step in reference['steps']}
    preferred = set()
    for index, decision in enumerate(decisions):
        prediction_index = decision['prediction_index']
        lower, upper = by_id[decision['reference_id']]['observation_frame_window']
        if checks[prediction_index]['valid_source_frame'] and lower <= predictions[prediction_index]['observation_frame'] <= upper:
            preferred.add(index)
    decisions[:] = assign_equivalences(decisions, preferred)
    predictions = apply_aliases(predictions, reference, decisions)
    align = equivalent_alignment(grader)
    window_checks = [{'valid_source_frame': True} for step in predictions]
    for name, images in (('core_action_only', None), ('core_action_and_window', window_checks), ('core_joint', checks)):
        report[name] = score_primary(predictions, reference['steps'], rubric, images, policy, grader)
    report['strict_full_event_action_only'] = grader.metrics(
        predictions, reference['steps'], align(predictions, reference['steps'], rubric, None, True))
    report['score'] = report['core_joint']['f1']
    windows = timing_checks(data, predictions, reference, manifest, rubric, grader.compatible,
                           report['source_frame_checks'])
    for source, timing in zip(report['source_frame_checks'], windows):
        source.update(timing)
        source['valid_pair'] = source['valid_source_frame'] and source['valid_pre_action_window']
    report.update(pair_metrics(data, predictions, report['source_frame_checks']))
    report['invalid_pre_action_windows'] = sum(not check['valid_pre_action_window'] for check in report['source_frame_checks'])


def excerpt(text, budget=12000):
    if len(text) <= budget:
        return text
    half = budget // 2
    return text[:half] + '\n[Middle omitted from bounded evidence]\n' + text[-half:]


def compact_report(report):
    def error_text(value):
        return str(value).encode('utf-8', errors='replace')[:240].decode('utf-8', errors='ignore')

    summary = {name: report[name] for name in (
        'status', 'score', 'raw_predicted_steps', 'canonical_predicted_steps',
        'missing_or_invalid_observation_files', 'authenticity_fraction', 'validated_raw_observations',
        'source_frame_count', 'image_rule', 'pair_compliance', 'compliant_pairs', 'evaluated_pairs',
        'invalid_pre_action_windows', 'pair_rule', 'elapsed_seconds', 'reference_sha256', 'source_timing') if name in report}
    summary['errors'] = [error_text(error) for error in report.get('errors', [])[:20]]
    summary['source_frame_checks'] = []
    results = report.get('source_frame_checks', [])
    failures = [index for index, result in enumerate(results)
                if not result.get('valid_pair', result['valid_source_frame'])]
    selected = failures[:DETAIL_LIMIT]
    if len(selected) < DETAIL_LIMIT:
        selected += spread_sample([index for index in range(len(results)) if index not in selected],
                                  DETAIL_LIMIT - len(selected))
    summary['omitted_image_detail_count'] = len(results) - len(selected)
    for index in sorted(selected):
        result = results[index]
        bounded = {name: value for name, value in result.items() if name not in ('prediction_indices', 'error')}
        indices = result.get('prediction_indices', [])
        bounded.update(prediction_indices=indices[:8], merged_source_count=len(indices))
        if 'error' in result:
            bounded['error'] = error_text(result['error'])
        summary['source_frame_checks'].append(bounded)
    for name in ('core_action_only', 'core_action_and_window', 'core_joint', 'strict_full_event_action_only'):
        if name not in report:
            continue
        metric = report[name]
        summary[name] = {field: metric[field] for field in (
            'f1', 'precision', 'recall', 'matched', 'predicted', 'reference',
            'complete_trajectory', 'per_type', 'excluded_reference_actions',
            'whitespace_predictions_diagnostic_only') if field in metric}
        summary[name]['unmatched_reference_ids_preview'] = metric['unmatched_reference_ids'][:16]
        summary[name]['unmatched_prediction_count'] = len(metric['unmatched_prediction_indices'])
    return summary


def documentation_evidence(case_id, task_root, data, report):
    relative = Path('cases') / case_id / 'output/qa_report.txt'
    if data is None or not data['steps'] or not ordinary_path(task_root, relative):
        return None
    path = task_root / relative
    try:
        with path.open('r', encoding='utf-8') as stream:
            text = stream.read(64000)
    except (FileNotFoundError, NotADirectoryError, UnicodeError):
        return None
    if not text.strip():
        return None
    manifest = json.loads((task_root / 'batch_manifest.json').read_text())
    case = next(row for row in manifest['cases'] if row['case_id'] == case_id)
    return {
        'case': case_id, 'workflow': case['title'], 'application': case['application'],
        'video_duration_seconds': case['duration_seconds'],
        'instruction': excerpt(data['instruction']), 'qa_report': excerpt(text),
        'report_bytes': path.stat().st_size,
        'report_selection': 'first 64000 characters, then first/last 6000 if necessary',
        'submitted_steps': len(data['steps']),
        'first_onset': data['steps'][0]['timestamp'],
        'last_onset': data['steps'][-1]['timestamp'],
        'action_recall': report.get('core_action_only', {}).get('recall', 0),
        'missing_observations': report.get('missing_or_invalid_observation_files', 0),
        'invalid_observation_windows': report.get('invalid_pre_action_windows', 0),
    }
