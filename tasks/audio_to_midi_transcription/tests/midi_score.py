from bisect import bisect_right
from collections import defaultdict, deque
from io import BytesIO
from pathlib import Path
import stat

import mido
import numpy as np
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import maximum_bipartite_matching


ONSET_TOL = 0.05
DRUM_WINDOW = 0.03
MAX_SHIFT = 0.1
EPSILON = 1e-9
ROUNDING_MARGIN = 0.00005
DRUM_CLASSES = {
    "kick": (35, 36),
    "snare": (37, 38, 39, 40),
    "hihat_closed": (42, 44),
    "hihat_open": (46,),
    "tom": (41, 43, 45, 47, 48, 50),
    "crash": (49, 52, 55, 57),
    "ride": (51, 53, 59),
}
DRUM_NOTE_CLASS = {note: name for name, notes in DRUM_CLASSES.items() for note in notes}


class Rejected(ValueError):
    pass


def read_parts(path: Path, manifest: list[dict], *, strict=True) -> dict:
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError as error:
        raise Rejected("missing MIDI file") from error
    if not stat.S_ISREG(mode):
        raise Rejected("missing or non-regular MIDI file")
    content = path.read_bytes()
    parser_limit = mido.midifiles.midifiles.MAX_MESSAGE_LENGTH
    try:
        mido.midifiles.midifiles.MAX_MESSAGE_LENGTH = max(parser_limit, len(content))
        midi = mido.MidiFile(file=BytesIO(content))
    except (ValueError, EOFError, OSError, KeyError, IndexError, TypeError) as error:
        raise Rejected(f"unparseable MIDI: {type(error).__name__}") from error
    finally:
        mido.midifiles.midifiles.MAX_MESSAGE_LENGTH = parser_limit
    if midi.type != 1:
        raise Rejected(f"MIDI type {midi.type}; expected type 1")
    expected = {part["name"]: part for part in manifest}
    absolute_tracks = []
    tempo_events = [(0, -1, 500000)]
    for track_index, track in enumerate(midi.tracks):
        tick = 0
        events = []
        for message in track:
            tick += message.time
            events.append((tick, message))
            if message.type == "set_tempo":
                if message.tempo <= 0:
                    raise Rejected("nonpositive tempo")
                tempo_events.append((tick, track_index, message.tempo))
        absolute_tracks.append(events)
    tempo_events.sort(key=lambda item: (item[0], item[1]))
    ticks, seconds, tempos = [0], [0.0], [500000]
    resolution = midi.ticks_per_beat
    if resolution == 0:
        raise Rejected("invalid MIDI time division")
    if resolution > 0:
        for tick, _, tempo in tempo_events:
            elapsed = seconds[-1] + (tick - ticks[-1]) * tempos[-1] / (resolution * 1e6)
            if tick == ticks[-1]:
                tempos[-1] = tempo
            else:
                ticks.append(tick)
                seconds.append(elapsed)
                tempos.append(tempo)

        def timestamp(tick):
            index = bisect_right(ticks, tick) - 1
            return seconds[index] + (tick - ticks[index]) * tempos[index] / (resolution * 1e6)
    else:
        division = resolution & 0xFFFF
        frames = 256 - (division >> 8)
        frame_ticks = division & 255
        if frames not in (24, 25, 29, 30) or not frame_ticks:
            raise Rejected("invalid SMPTE division")
        rate = 30000 / 1001 if frames == 29 else frames

        def timestamp(tick):
            return tick / (rate * frame_ticks)

    collected = {}
    for events in absolute_tracks:
        name = next((message.name for _, message in events if message.type == "track_name"), "")
        note_events = [(tick, message) for tick, message in events if message.type in ("note_on", "note_off")]
        has_notes = any(message.type == "note_on" and message.velocity > 0 for _, message in note_events)
        if not has_notes and name not in expected:
            continue
        if name not in expected or name in collected:
            raise Rejected("track names do not match manifest exactly, or are duplicated")
        part = expected[name]
        active = defaultdict(deque)
        notes = []
        for tick, message in note_events:
            identity = (message.channel, message.note)
            if message.type == "note_on" and message.velocity > 0:
                if part["is_drum"] and message.channel != 9:
                    raise Rejected(f"drum part {name} is off channel 10")
                if part["is_drum"] and message.note not in DRUM_NOTE_CLASS:
                    raise Rejected(f"drum part {name} uses unsupported GM note {message.note}")
                if not part["is_drum"] and message.channel == 9:
                    raise Rejected(f"pitched part {name} has notes on channel 10")
                active[identity].append(len(notes))
                notes.append([timestamp(tick), np.nan, message.note])
            elif active[identity]:
                note_index = active[identity].popleft()
                notes[note_index][1] = timestamp(tick)
        array = np.array(sorted(notes, key=lambda note: (note[0], note[2])), dtype=float).reshape(-1, 3)
        collected[name] = {"intervals": array[:, :2], "pitches": array[:, 2].astype(int)}
    if collected.keys() != expected.keys():
        raise Rejected("track names do not match manifest exactly")
    return collected


def onset_matches(reference, estimate, shift, window):
    reference_index = estimate_index = matches = 0
    margin = ROUNDING_MARGIN if window == ONSET_TOL else 0.0
    threshold = window + margin
    while reference_index < len(reference) and estimate_index < len(estimate):
        delta = reference[reference_index] - estimate[estimate_index] - shift
        distance = abs(delta)
        within = distance <= window if not margin else (
            distance < threshold - 1e-12 or
            (abs(distance - threshold) <= 1e-12 and np.round(distance, 4) <= window)
        )
        if within:
            matches += 1
            reference_index += 1
            estimate_index += 1
        elif delta < 0:
            reference_index += 1
        else:
            estimate_index += 1
    return matches


def f1(matches, reference_count, estimate_count):
    return 2.0 * matches / (reference_count + estimate_count) if reference_count + estimate_count else 1.0


def pitched_f1(reference, estimate, shift, offsets=False):
    matches = 0
    for pitch in sorted(set(reference["pitches"]) & set(estimate["pitches"])):
        ref_intervals = reference["intervals"][reference["pitches"] == pitch]
        est_intervals = estimate["intervals"][estimate["pitches"] == pitch]
        if not offsets:
            matches += onset_matches(ref_intervals[:, 0], est_intervals[:, 0], shift, ONSET_TOL)
            continue
        rows, columns = [], []
        for estimate_index, (start, end) in enumerate(est_intervals + shift):
            lower = np.searchsorted(ref_intervals[:, 0], start - ONSET_TOL - ROUNDING_MARGIN)
            upper = np.searchsorted(ref_intervals[:, 0], start + ONSET_TOL + ROUNDING_MARGIN, side="right")
            candidates = ref_intervals[lower:upper]
            tolerance = np.maximum(0.05, 0.2 * (candidates[:, 1] - candidates[:, 0]))
            valid = np.flatnonzero((np.round(np.abs(candidates[:, 1] - end), 4) <= tolerance) &
                                   (np.round(np.abs(candidates[:, 0] - start), 4) <= ONSET_TOL))
            rows.extend((valid + lower).tolist())
            columns.extend([estimate_index] * len(valid))
        if rows:
            graph = csr_matrix((np.ones(len(rows)), (rows, columns)), shape=(len(ref_intervals), len(est_intervals)))
            matches += int(np.count_nonzero(maximum_bipartite_matching(graph, perm_type="column") >= 0))
    return f1(matches, len(reference["pitches"]), len(estimate["pitches"]))


def drum_onsets(part):
    groups = defaultdict(list)
    for onset, pitch in zip(part["intervals"][:, 0], part["pitches"]):
        groups[DRUM_NOTE_CLASS.get(int(pitch), "invalid")].append(onset)
    return {name: np.array(sorted(onsets)) for name, onsets in groups.items()}


def drum_scores(reference, estimate, shift):
    ref_groups, est_groups = drum_onsets(reference), drum_onsets(estimate)
    scores = {}
    for name in sorted(ref_groups.keys() | est_groups.keys()):
        ref_onsets, est_onsets = ref_groups.get(name, []), est_groups.get(name, [])
        scores[name] = f1(onset_matches(ref_onsets, est_onsets, shift, DRUM_WINDOW), len(ref_onsets), len(est_onsets))
    ref_hat = sorted([*ref_groups.get("hihat_closed", []), *ref_groups.get("hihat_open", [])])
    est_hat = sorted([*est_groups.get("hihat_closed", []), *est_groups.get("hihat_open", [])])
    if ref_hat or est_hat:
        scores["hihat_all"] = f1(onset_matches(ref_hat, est_hat, shift, DRUM_WINDOW), len(ref_hat), len(est_hat))
    return scores


class MatchGroup:
    def __init__(self, reference, estimate, metric, window, offsets=False):
        self.reference = reference
        self.estimate = estimate
        self.metric = metric
        self.window = window
        self.offsets = offsets
        rows, columns, starts, ends = [], [], [], []
        onset_limit = window + (ROUNDING_MARGIN if window == ONSET_TOL else 0)
        for estimate_index, interval in enumerate(estimate):
            if offsets and not np.isfinite(interval[1]):
                continue
            lower = np.searchsorted(reference[:, 0], interval[0] - MAX_SHIFT - onset_limit)
            upper = np.searchsorted(reference[:, 0], interval[0] + MAX_SHIFT + onset_limit, side="right")
            candidates = reference[lower:upper]
            onset_delta = candidates[:, 0] - interval[0]
            start = np.maximum(-MAX_SHIFT, onset_delta - onset_limit)
            end = np.minimum(MAX_SHIFT, onset_delta + onset_limit)
            if offsets:
                tolerance = np.maximum(.05, .2 * (candidates[:, 1] - candidates[:, 0]))
                end_limit = (np.floor(tolerance * 10000) + .5) / 10000
                end_delta = candidates[:, 1] - interval[1]
                start = np.maximum(start, end_delta - end_limit)
                end = np.minimum(end, end_delta + end_limit)
            valid = np.flatnonzero(start <= end)
            rows.extend((valid + lower).tolist())
            columns.extend([estimate_index] * len(valid))
            starts.extend(start[valid].tolist())
            ends.extend(end[valid].tolist())
        self.rows = np.array(rows, dtype=int)
        self.columns = np.array(columns, dtype=int)
        self.boundaries = np.unique([*starts, *ends])

    def matches(self, shift):
        if not self.offsets:
            return onset_matches(self.reference[:, 0], self.estimate[:, 0], shift, self.window)
        reference = self.reference[self.rows]
        estimate = self.estimate[self.columns] + shift
        tolerance = np.maximum(.05, .2 * (reference[:, 1] - reference[:, 0]))
        valid = ((np.round(np.abs(reference[:, 0] - estimate[:, 0]), 4) <= ONSET_TOL) &
                 (np.round(np.abs(reference[:, 1] - estimate[:, 1]), 4) <= tolerance))
        if not valid.any():
            return 0
        graph = csr_matrix((np.ones(np.count_nonzero(valid)), (self.rows[valid], self.columns[valid])),
                           shape=(len(self.reference), len(self.estimate)))
        return int(np.count_nonzero(maximum_bipartite_matching(graph, perm_type="column") >= 0))


def alignment_plan(reference, estimate, manifest):
    groups, denominators, weights, constraints = [], [], [], []

    def add_metric(ref_part, est_part, window, offsets=False, pitched=False):
        metric = len(denominators)
        denominators.append(len(ref_part["intervals"]) + len(est_part["intervals"]))
        weights.append(0.0)
        if pitched:
            for pitch in sorted(set(ref_part["pitches"]) & set(est_part["pitches"])):
                ref_intervals = ref_part["intervals"][ref_part["pitches"] == pitch]
                est_intervals = est_part["intervals"][est_part["pitches"] == pitch]
                groups.append(MatchGroup(ref_intervals, est_intervals, metric, window, offsets))
        else:
            groups.append(MatchGroup(ref_part["intervals"], est_part["intervals"], metric, window))
        return metric

    def onset_part(onsets):
        return {"intervals": np.column_stack((onsets, onsets))}

    for part in manifest:
        ref_part, est_part = reference[part["name"]], estimate[part["name"]]
        if not part["is_drum"]:
            metrics = [add_metric(ref_part, est_part, ONSET_TOL, pitched=True)]
            constraints.append(({metrics[0]: 1.0}, .90))
            if part["offsets_scored"]:
                metrics.append(add_metric(ref_part, est_part, ONSET_TOL, offsets=True, pitched=True))
                constraints.append(({metrics[-1]: 1.0}, .75))
            for metric in metrics:
                weights[metric] = 1 / (len(manifest) * len(metrics))
            continue
        ref_classes, est_classes = drum_onsets(ref_part), drum_onsets(est_part)
        classes = sorted(ref_classes.keys() | est_classes.keys())
        class_metrics = {}
        for name in classes:
            metric = add_metric(onset_part(ref_classes.get(name, [])), onset_part(est_classes.get(name, [])), DRUM_WINDOW)
            weights[metric] = 1 / (len(manifest) * len(classes))
            class_metrics[metric] = 1 / len(classes)
            if name in ("kick", "snare") and name in ref_classes:
                constraints.append(({metric: 1.0}, .85))
        constraints.append((class_metrics, .75))
        if "hihat_closed" in ref_classes or "hihat_open" in ref_classes:
            ref_hat = sorted([*ref_classes.get("hihat_closed", []), *ref_classes.get("hihat_open", [])])
            est_hat = sorted([*est_classes.get("hihat_closed", []), *est_classes.get("hihat_open", [])])
            metric = add_metric(onset_part(ref_hat), onset_part(est_hat), DRUM_WINDOW)
            constraints.append(({metric: 1.0}, .85))
    acceptance = np.zeros((len(constraints), len(denominators)))
    for index, (coefficients, _) in enumerate(constraints):
        for metric, coefficient in coefficients.items():
            acceptance[index, metric] = coefficient
    return groups, np.array(denominators), np.array(weights), acceptance, np.array([value for _, value in constraints])


def best_shifts(reference, estimate, manifest):
    at_zero = evaluate_parts(reference, estimate, manifest, 0.0)
    if all(part["quality"] == 1.0 and part["passed"] for part in at_zero):
        return 0.0, 0.0
    groups, denominators, weights, acceptance, thresholds = alignment_plan(reference, estimate, manifest)
    events = defaultdict(set)
    events[-MAX_SHIFT] = set(range(len(groups)))
    events[MAX_SHIFT] = set(range(len(groups)))
    events[0.0] = set()
    for group_index, group in enumerate(groups):
        for boundary in group.boundaries:
            events[float(boundary)].add(group_index)
    boundaries = sorted(events)
    group_counts = np.zeros(len(groups), dtype=int)
    metric_counts = np.zeros(len(denominators), dtype=int)
    values = np.where(denominators == 0, 1.0, 0.0)
    best_quality = best_success = None

    def update(shift, affected):
        nonlocal best_quality, best_success
        for group_index in affected:
            group = groups[group_index]
            matches = group.matches(shift)
            metric_counts[group.metric] += matches - group_counts[group_index]
            group_counts[group_index] = matches
            if denominators[group.metric]:
                values[group.metric] = 2 * metric_counts[group.metric] / denominators[group.metric]
        quality = round(float(values @ weights), 12)
        passed = bool(np.all(acceptance @ values >= thresholds))
        candidate = (quality, -abs(shift), -shift)
        if best_quality is None or candidate > best_quality:
            best_quality = candidate
        if passed and (best_success is None or candidate > best_success):
            best_success = candidate
        return passed and quality == 1.0

    previous_affected = set()
    for index, boundary in enumerate(boundaries):
        if update(boundary, events[boundary] | previous_affected):
            return float(boundary), float(boundary)
        if index + 1 < len(boundaries):
            midpoint = (boundary + boundaries[index + 1]) / 2
            if update(midpoint, events[boundary]):
                return float(midpoint), float(midpoint)
        previous_affected = events[boundary]
    selected = best_success if best_success is not None else best_quality
    return float(-selected[2]), float(-best_quality[2])


def evaluate_parts(reference, estimate, manifest, shift):
    results = []
    for part in manifest:
        name = part["name"]
        ref_part, est_part = reference[name], estimate[name]
        entry = {"name": name, "is_drum": part["is_drum"], "ref_notes": len(ref_part["pitches"]), "est_notes": len(est_part["pitches"])}
        if part["is_drum"]:
            scores = drum_scores(ref_part, est_part, shift)
            ref_classes = drum_onsets(ref_part)
            core = [scores.get(name, 0) for name in ("kick", "snare") if name in ref_classes]
            if "hihat_closed" in ref_classes or "hihat_open" in ref_classes:
                core.append(scores.get("hihat_all", 0))
            class_values = [value for name, value in scores.items() if name != "hihat_all"]
            mean = float(np.mean(class_values)) if class_values else 0.0
            entry.update(class_f1=scores, mean_class_f1=mean, quality=mean,
                         passed=all(value >= .85 for value in core) and mean >= .75)
        else:
            onset = pitched_f1(ref_part, est_part, shift)
            entry.update(onset_f1=onset, quality=onset, passed=onset >= .90)
            if part["offsets_scored"]:
                offset = pitched_f1(ref_part, est_part, shift, offsets=True)
                entry.update(offset_f1=offset, quality=(onset + offset) / 2,
                             passed=entry["passed"] and offset >= .75)
        results.append(entry)
    return results


def evaluate_track(track_id, spec, output_dir, ground_truth_dir):
    manifest = spec["parts"]
    reference = read_parts(ground_truth_dir / f"{track_id}.mid", manifest)
    result = {"track_id": track_id, "passed": False, "score": 0.0}
    try:
        estimate = read_parts(output_dir / f"{track_id}.mid", manifest)
    except Rejected as error:
        return {**result, "rejected": str(error)}
    shift, quality_shift = best_shifts(reference, estimate, manifest)
    parts = evaluate_parts(reference, estimate, manifest, shift)
    quality_parts = parts if shift == quality_shift else evaluate_parts(reference, estimate, manifest, quality_shift)
    return {**result, "passed": all(part["passed"] for part in parts),
            "score": float(np.mean([part["quality"] for part in quality_parts])),
            "shift_seconds": shift, "parts": parts,
            "quality_shift_seconds": quality_shift, "quality_parts": quality_parts}
