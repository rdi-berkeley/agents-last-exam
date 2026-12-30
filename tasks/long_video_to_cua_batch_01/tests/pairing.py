from bisect import bisect_left, bisect_right
import math

from equivalence import assign_equivalences


def frame_window(onset_frame, manifest, rubric, previous_end_frame=None, lower_bound=0):
    fps = manifest['fps']
    lower = max(0, lower_bound, math.ceil(onset_frame - rubric['onset_tolerance_seconds'] * fps))
    upper = min(manifest['frame_count'] - 1,
                math.ceil(onset_frame - rubric['observation_guard_seconds'] * fps) - 1)
    if previous_end_frame is not None:
        after_previous = math.floor(previous_end_frame) + 1
        if after_previous <= upper:
            lower = max(lower, after_previous)
    return lower, upper


def local_window(timestamp, manifest, rubric, previous_end=None, lower_bound=0):
    fps = manifest['fps']
    return frame_window(timestamp * fps, manifest, rubric,
                        previous_end * fps if previous_end is not None else None, lower_bound)


def reference_windows(reference, manifest, rubric, observed=None):
    observed = observed or {}
    previous_end_frame = None
    steps = []
    for step in reference['steps']:
        timing = observed.get(step['id'])
        onset_frame = timing['onset_frame'] if timing else step['timestamp'] * manifest['fps']
        window = frame_window(onset_frame, manifest, rubric, previous_end_frame)
        projected = {**step, 'observation_frame_window': list(window),
                     '_window_basis': 'source_observed_event_window' if timing else 'reference_event_window'}
        if timing:
            projected.update(timestamp=timing['onset_frame'] / manifest['fps'],
                             end_timestamp=timing['end_frame'] / manifest['fps'],
                             _logged_timestamp=step['timestamp'], _logged_end_timestamp=step['end_timestamp'])
        steps.append(projected)
        if step['action']['type'] in rubric['core_types']:
            previous_end_frame = timing['end_frame'] if timing else step['end_timestamp'] * manifest['fps']
    if any(later['timestamp'] < earlier['timestamp'] for earlier, later in zip(steps, steps[1:])):
        raise RuntimeError('Source-visible timing conflicts with reference event order')
    return {**reference, 'steps': steps}


def score_primary(predictions, references, rubric, checks, policy, grader):
    def whitespace_only(step):
        return step['action']['type'] == 'type' and not step['action']['text'].strip()

    def diagnostic_form(step):
        if step['action']['type'] != 'type':
            return step
        return {**step, 'action': {**step['action'], 'text': step['action']['text'].strip()}}

    core = set(rubric['core_types'])
    candidates = [step for step in predictions if step['action']['type'] in core and not whitespace_only(step)]
    targets = [step for step in references if step['action']['type'] in core]
    primary = [policy['actions'][step['id']]['scope'] == 'primary' for step in targets]
    times = [step['timestamp'] for step in targets]
    tree = [None] * (len(targets) + 1)

    def prefix(position):
        best = None
        while position:
            node = tree[position]
            if node is not None and (best is None or node[0] > best[0]):
                best = node
            position -= position & -position
        return best

    tolerance = rubric['onset_tolerance_seconds']
    for candidate_index, candidate in enumerate(candidates):
        pending = []
        first = bisect_left(times, candidate['timestamp'] - tolerance)
        last = bisect_right(times, candidate['timestamp'] + tolerance)
        for target_index in range(first, last):
            target = targets[target_index]
            identity = candidate.get('_equivalent_reference_id')
            if identity is not None and identity != target['id']:
                continue
            actual, expected = (candidate, target) if primary[target_index] else (
                diagnostic_form(candidate), diagnostic_form(target))
            if not grader.compatible(actual, expected, rubric):
                continue
            if primary[target_index] and checks is not None:
                lower, upper = target['observation_frame_window']
                if (not checks[candidate['_canonical_index']]['valid_source_frame']
                        or not lower <= candidate['observation_frame'] <= upper):
                    continue
            previous = prefix(target_index)
            primary_count, diagnostic_count = previous[0] if previous is not None else (0, 0)
            weight = (primary_count + int(primary[target_index]), diagnostic_count + int(not primary[target_index]))
            pending.append((target_index + 1, (weight, candidate_index, target_index, previous)))
        for position, node in pending:
            while position < len(tree):
                if tree[position] is None or node[0] > tree[position][0]:
                    tree[position] = node
                position += position & -position
    selected = []
    node = prefix(len(targets))
    while node is not None:
        weight, candidate_index, target_index, node = node
        selected.append((candidate_index, target_index))
    selected.reverse()
    neutral = [(candidate_index, target_index) for candidate_index, target_index in selected if not primary[target_index]]
    neutral_indices = {candidate_index for candidate_index, target_index in neutral}
    counted_indices = [index for index in range(len(candidates)) if index not in neutral_indices]
    reference_indices = [index for index, is_primary in enumerate(primary) if is_primary]
    prediction_positions = {index: position for position, index in enumerate(counted_indices)}
    reference_positions = {index: position for position, index in enumerate(reference_indices)}
    matches = [(prediction_positions[candidate_index], reference_positions[target_index])
               for candidate_index, target_index in selected if primary[target_index]]
    report = grader.metrics([candidates[index] for index in counted_indices],
                            [targets[index] for index in reference_indices], matches)
    report['diagnostic_predictions_omitted_from_precision'] = [
        {'prediction_indices': candidates[candidate_index]['_source_indices'],
         'reference_id': targets[target_index]['id']} for candidate_index, target_index in neutral]
    report['whitespace_predictions_diagnostic_only'] = sum(whitespace_only(step) for step in predictions)
    report['excluded_reference_actions'] = sum(not is_primary for is_primary in primary)
    return report


def match_events(predictions, references, rubric, compatible, source_validity=None):
    by_id = {step['id']: index for index, step in enumerate(references)}
    times = [step['timestamp'] for step in references]
    anchors = [(index, by_id[step['_equivalent_reference_id']])
               for index, step in enumerate(predictions) if '_equivalent_reference_id' in step]
    anchor_predictions = [candidate for candidate, target in anchors]
    decisions = []
    preferred = set()
    tolerance = rubric['onset_tolerance_seconds']
    for index, step in enumerate(predictions):
        identity = step.get('_equivalent_reference_id')
        position = bisect_left(anchor_predictions, index)
        lower_reference = anchors[position - 1][1] + 1 if position else 0
        upper_reference = anchors[position][1] if position < len(anchors) else len(references)
        if identity is not None:
            candidates = [by_id[identity]]
        else:
            first = bisect_left(times, step['timestamp'] - tolerance)
            last = bisect_right(times, step['timestamp'] + tolerance)
            candidates = range(first, last)
        for target in candidates:
            event = references[target]
            if identity is None and not compatible(step, event, rubric):
                continue
            if identity is None and not lower_reference <= target < upper_reference:
                continue
            lower, upper = event['observation_frame_window']
            authentic = source_validity is None or source_validity[index]
            if identity is not None or (authentic and lower <= step['observation_frame'] <= upper):
                preferred.add(len(decisions))
            decisions.append({'prediction_index': index, 'reference_index': target,
                              'reference_id': event['id'], 'accepted': True})
    return {decision['prediction_index']: references[decision['reference_index']]
            for decision in assign_equivalences(decisions, preferred) if decision['accepted']}


def timing_checks(data, predictions, reference, manifest, rubric, compatible, source_checks=None):
    source_validity = None if source_checks is None else [
        all(source_checks[index]['valid_source_frame'] for index in step['_source_indices'])
        for step in predictions]
    matched = match_events(predictions, reference['steps'], rubric, compatible, source_validity)
    core_ends = sorted(step['end_timestamp'] for step in reference['steps']
                       if step['action']['type'] in rubric['core_types'])
    groups = list(predictions)
    covered = {index for group in groups for index in group['_source_indices']}
    groups.extend({**step, '_source_indices': [index]} for index, step in enumerate(data['steps'])
                  if index not in covered)
    results = [None] * len(data['steps'])
    for group_index, group in enumerate(groups):
        timestamp = group['timestamp']
        event = matched.get(group_index)
        if event is not None:
            lower, upper = event['observation_frame_window']
            basis = event.get('_window_basis', 'reference_event_window')
            if '_equivalent_reference_id' in group:
                basis = 'equivalent_' + basis
        else:
            previous = bisect_left(core_ends, timestamp)
            previous_end = core_ends[previous - 1] if previous else None
            lower, upper = local_window(timestamp, manifest, rubric, previous_end)
            basis = ('unmatched_reference_event' if group_index < len(predictions)
                     else 'submitted_onset_window')
        lower_bound = lower
        assigned_or_ignored = event is not None or group_index >= len(predictions)
        for position, index in enumerate(group['_source_indices']):
            step = data['steps'][index]
            frame = step['observation_frame']
            selected_window = (lower, upper)
            valid = assigned_or_ignored and lower <= frame <= upper
            selected_basis = basis
            if not valid and position and assigned_or_ignored:
                selected_window = local_window(step['timestamp'], manifest, rubric, lower_bound=lower_bound)
                valid = selected_window[0] <= frame <= selected_window[1]
                selected_basis = 'split_segment_window'
            results[index] = {'valid_pre_action_window': valid, 'window_basis': selected_basis,
                              'reference_id': event['id'] if event is not None else None,
                              'observation_frame_window': list(selected_window)}
    if any(result is None for result in results):
        raise RuntimeError('Timing validation did not cover every submitted pair')
    return results
