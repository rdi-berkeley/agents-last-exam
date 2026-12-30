from bisect import bisect_right
import json
from pathlib import Path
import subprocess
import tempfile
from threading import Timer

import numpy as np
from PIL import Image


SCAN_SIZE = (384, 288)
MAX_VIEWS = 8


def frame_features(image):
    pixels = np.asarray(image, dtype=np.int16)
    red = ((pixels[:, :, 0] > 110) & (pixels[:, :, 0] > pixels[:, :, 1] * 1.35)
           & (pixels[:, :, 0] > pixels[:, :, 2] * 1.25))
    counts = red.sum(axis=0)
    column = int(np.argmax(counts))
    rows = np.flatnonzero(red[:, max(0, column - 1):column + 2].any(axis=1))
    cursor = None
    if len(rows):
        runs = np.split(rows, np.flatnonzero(np.diff(rows) > 4) + 1)
        longest = max(runs, key=len)
        if len(longest) >= 6:
            cursor = [column / image.width, float(longest[0]) / image.height,
                      float(longest[-1]) / image.height]
    grey = pixels.mean(axis=2).astype(np.uint8)
    grey[red] = 255
    signature = np.asarray(Image.fromarray(grey).resize((96, 72), Image.Resampling.BOX), dtype=np.float32) / 255
    return {'signature': signature, 'cursor': cursor, 'contrast': float(np.std(signature))}


def distance(first, second):
    if first.get('intro', False) != second.get('intro', False):
        return 1.0
    delta = np.abs(first['signature'] - second['signature'])
    tiles = delta.reshape(9, 8, 12, 8).mean(axis=(1, 3))
    content = max(float(delta.mean()), float(tiles.max()) * .2)
    if (first['cursor'] is None) != (second['cursor'] is None):
        return max(content, 1.0)
    if first['cursor'] is not None:
        content = max(content, max(abs(left - right) for left, right in zip(first['cursor'], second['cursor'])) * .2)
    return content


def choose_intervals(intervals, mandatory, budget=MAX_VIEWS):
    selected = list(dict.fromkeys(mandatory))
    representatives = [dict(interval, frame=(interval['first'] + interval['last']) // 2) for interval in intervals]
    selected_states = [next((state for state in representatives if state['first'] <= frame <= state['last']),
                            min(representatives, key=lambda state: abs(state['frame'] - frame))) for frame in selected]
    remaining = [state for state in representatives if state['frame'] not in selected]
    abrupt = [state for state in remaining if min(distance(state, chosen) for chosen in selected_states) >= .006]
    if abrupt and len(selected) < budget:
        state = max(abrupt, key=lambda item: (item.get('transition_strength', 0),
                                             item['end'] - item['start'], -item['first']))
        selected.append(state['frame'])
        selected_states.append(state)
        remaining = [item for item in remaining if item is not state]
    while remaining and len(selected) < budget:
        state = max(remaining, key=lambda item: (
            min(distance(item, chosen) for chosen in selected_states),
            item['end'] - item['start'], -item['first']))
        novelty = min(distance(state, chosen) for chosen in selected_states)
        if novelty < .006:
            break
        selected.append(state['frame'])
        selected_states.append(state)
        remaining = [item for item in remaining if item is not state]
    return sorted(selected)


def frame_timestamps(video):
    result = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0',
                             '-show_frames', '-show_entries', 'frame=best_effort_timestamp_time',
                             '-of', 'json', str(video)], capture_output=True, text=True, timeout=120)
    if result.returncode or result.stderr.strip():
        raise RuntimeError('Native visual timeline extraction failed: ' + result.stderr[-2000:])
    timestamps = [float(frame['best_effort_timestamp_time']) for frame in json.loads(result.stdout)['frames']]
    if not timestamps or not all(np.isfinite(timestamps)) or any(right < left for left, right in zip(timestamps, timestamps[1:])):
        raise RuntimeError('Unusable native visual timeline')
    return timestamps


def scan_video(video, expected, duration, observations, evidence):
    timestamps = frame_timestamps(video)
    evidence = Path(evidence)
    groups = [[] for _ in expected]
    width, height = SCAN_SIZE
    filters = f'scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:white'
    command = ['ffmpeg', '-nostdin', '-v', 'error', '-threads', '2', '-i', str(video),
               '-map', '0:v:0', '-an', '-filter_threads', '1', '-vf', filters,
               '-vsync', '0', '-pix_fmt', 'rgb24', '-f', 'rawvideo', '-threads', '2', 'pipe:1']
    previous = None
    with tempfile.TemporaryFile(dir=evidence) as errors:
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=errors)
        watchdog = Timer(360, process.kill)
        watchdog.start()
        try:
            for frame, second in enumerate(timestamps):
                data = process.stdout.read(width * height * 3)
                if len(data) != width * height * 3:
                    raise RuntimeError('Native visual scan ended before its frame timeline')
                features = frame_features(Image.frombytes('RGB', SCAN_SIZE, data))
                features['intro'] = second < expected[0]
                end = min(duration, timestamps[frame + 1] if frame + 1 < len(timestamps) else duration)
                changed = previous is not None and distance(features, previous) >= .006
                first_measure = max(0, min(len(expected) - 1, bisect_right(expected, second) - 1))
                last_measure = max(first_measure, min(len(expected) - 1, bisect_right(expected, end - 1e-9) - 1))
                for measure in range(first_measure, last_measure + 1):
                    start = max(second, expected[measure] if measure else 0)
                    finish = min(end, expected[measure + 1] if measure + 1 < len(expected) else duration)
                    current = groups[measure][-1] if groups[measure] else None
                    drifted = current is not None and distance(features, current) >= .035
                    if current is None or changed or drifted:
                        current = dict(features, measure=measure, first=frame, last=frame, start=start, end=finish,
                                       transition_strength=distance(features, previous) if previous is not None else 1.0)
                        groups[measure].append(current)
                    else:
                        current.update(last=frame, end=finish)
                previous = features
            if process.stdout.read(1):
                raise RuntimeError('Native visual scan has frames absent from its timeline')
            process.wait(timeout=30)
            errors.seek(0)
            diagnostic = errors.read().decode(errors='replace')
            if process.returncode or diagnostic.strip():
                raise RuntimeError('Native visual scan failed: ' + diagnostic[-2000:])
        finally:
            watchdog.cancel()
            if process.poll() is None:
                process.kill()
            process.wait()
            process.stdout.close()
    selections = []
    manifest = []
    for measure, (intervals, times) in enumerate(zip(groups, observations)):
        if not intervals:
            raise RuntimeError('No decoded frame for a performed measure')
        mandatory = [(max(0, bisect_right(timestamps, second) - 1), second) for second in times]
        if measure == 0:
            mandatory.append((0, timestamps[0]))
        if measure == len(expected) - 1:
            mandatory.append((len(timestamps) - 1, timestamps[-1]))
        mandatory_frames = [frame for frame, _ in mandatory]
        selected = choose_intervals(intervals, mandatory_frames,
                                    MAX_VIEWS - len(mandatory) + len(set(mandatory_frames)))
        samples = list(mandatory)
        for frame in selected:
            if frame not in mandatory_frames:
                interval = next(item for item in intervals if item['first'] <= frame <= item['last'])
                start = max(timestamps[frame], interval['start'])
                end = min(timestamps[frame + 1] if frame + 1 < len(timestamps) else duration, interval['end'])
                samples.append((frame, (start + end) / 2))
        samples.sort(key=lambda sample: sample[1])
        selections.append([frame for frame, _ in samples])
        manifest.append({'measure': measure + 1, 'selected_frames': [frame for frame, _ in samples],
                         'selected_seconds': [second for _, second in samples],
                         'cursor_absence_seconds': sum(max(0, interval['end'] - max(interval['start'], expected[0]))
                                                       for interval in intervals if interval['cursor'] is None),
                         'low_contrast_seconds': sum(interval['end'] - interval['start'] for interval in intervals
                                                     if interval['contrast'] < .01),
                         'intervals': [{key: value for key, value in interval.items() if key != 'signature'} for interval in intervals],
                         'detected_intervals': len(intervals),
                         'selected_interval_representatives': sum((interval['first'] + interval['last']) // 2 in selected for interval in intervals)})
    details = {'native_frames_scanned': len(timestamps), 'first_second': timestamps[0],
               'last_second': timestamps[-1], 'recording_end': duration, 'scan_resolution': SCAN_SIZE,
               'maximum_views_per_measure': MAX_VIEWS, 'measures': manifest,
               'cursor_absence_seconds': sum(measure['cursor_absence_seconds'] for measure in manifest),
               'low_contrast_seconds': sum(measure['low_contrast_seconds'] for measure in manifest),
               'selection': 'Every native frame scanned; split at cursor presence/position or notation changes and accumulated drift. '
                            'Retain early/later views, video first/last frames, strongest novel discontinuity, then farthest distinct interval states (duration breaks ties). '
                            'Signals only select evidence; Judges determine score, cursor and engraving correctness.',
               'excluded': 'No native frames excluded from the scan. Redundant interval states are represented by similar selected states. '
                           'More than eight distinct states in one measure are reduced by deterministic visual diversity; '
                           'unselected states and their spans remain listed, not claimed individually semantically verified.'}
    (evidence / 'continuity.json').write_text(json.dumps(details, indent=2))
    return selections, timestamps, details
