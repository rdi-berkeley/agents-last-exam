from fractions import Fraction
import json
import math
from statistics import median
import subprocess

from checks import InvalidSubmission, check_media_command


def finite_number(value, label):
    try:
        number = float(value)
    except (TypeError, ValueError) as error:
        raise InvalidSubmission(f'Unusable {label}') from error
    if not math.isfinite(number):
        raise InvalidSubmission(f'Nonfinite {label}')
    return number


def time_unit(value):
    try:
        unit = float(Fraction(str(value)))
    except (ValueError, ZeroDivisionError):
        return 0.0
    return unit if math.isfinite(unit) and unit > 0 else 0.0


def packet_span(stream, packets, duration):
    kind = stream['codec_type']
    rounding = 2 * time_unit(stream.get('time_base')) + 1e-6
    sample_rate = finite_number(stream.get('sample_rate', 1), 'sample rate')
    if sample_rate <= 0:
        raise InvalidSubmission('Invalid audio sample rate')
    spans = []
    for packet in packets:
        if 'D' in packet.get('flags', ''):
            continue
        start = finite_number(packet.get('pts_time'), 'packet presentation time')
        length = finite_number(packet.get('duration_time', 0), 'packet duration')
        if length < 0:
            raise InvalidSubmission('Negative media packet duration')
        skip, discard = 0, 0
        if kind == 'audio':
            for side in packet.get('side_data_list', []):
                skip += finite_number(side.get('skip_samples', 0), 'encoder priming') / sample_rate
                discard += finite_number(side.get('discard_padding', 0), 'encoder padding') / sample_rate
        spans.append((start + skip, start + length - discard, length))
    if not spans:
        raise InvalidSubmission(f'No presented {kind} packets')
    spans.sort()
    lengths = [length for _, _, length in spans if length > 0]
    if not lengths:
        lengths = [right[0] - left[0] for left, right in zip(spans, spans[1:]) if right[0] > left[0]]
    period = median(lengths) if lengths else time_unit(stream.get('avg_frame_rate'))
    if not lengths and period:
        period = 1 / period
    if period <= 0:
        raise InvalidSubmission('Cannot establish media frame/packet duration')
    effective = [(start, end if end > start else start + period) for start, end, _ in spans]
    start = min(begin for begin, _ in effective)
    end = max(finish for _, finish in effective)
    allowance = period + rounding
    if abs(start) > allowance or abs(end - duration) > allowance:
        raise InvalidSubmission(f'{kind} packet span {start:.6f}–{end:.6f}s differs from the recording')
    if kind == 'video' and max(begin for begin, _ in effective) >= duration + rounding:
        raise InvalidSubmission('An extra video frame starts after the recording ends')
    for key in ('start_time', 'duration'):
        value = stream.get(key)
        if value not in (None, 'N/A'):
            declared = finite_number(value, f'{kind} {key}')
            observed = start if key == 'start_time' else end - start
            if abs(declared - observed) > allowance:
                raise InvalidSubmission(f'{kind} metadata disagrees with its actual packet span')
    return {'stream_index': stream['index'], 'kind': kind, 'start': start, 'end': end,
            'packet_seconds': period, 'allowed_seconds': allowance, 'packets': len(effective)}


def inspect_timeline(probe, packets, duration):
    streams = [stream for stream in probe['streams'] if stream.get('codec_type') in ('video', 'audio')
               and not stream.get('disposition', {}).get('attached_pic')]
    if {stream['codec_type'] for stream in streams} != {'video', 'audio'}:
        raise InvalidSubmission('Both video and audio timelines are required')
    grouped = {stream['index']: [] for stream in streams}
    for packet in packets:
        if packet.get('stream_index') in grouped:
            grouped[packet['stream_index']].append(packet)
    spans = [packet_span(stream, grouped[stream['index']], duration) for stream in streams]
    allowance = max(span['allowed_seconds'] for span in spans)
    container = probe['format']
    start = finite_number(container.get('start_time', 0), 'container start time')
    length = finite_number(container['duration'], 'container duration')
    if abs(start) > allowance or abs(start + length - duration) > allowance:
        raise InvalidSubmission('Container span differs from the recording beyond encoding rounding')
    audio_padding = next((max(0, span['end'] - duration) + span['allowed_seconds']
                          for span in spans if span['kind'] == 'audio'), 0)
    return {'streams': spans, 'container_start': start, 'container_end': start + length,
            'audio_padding_seconds': audio_padding}


def check_media_timeline(path, probe, duration):
    result = subprocess.run(
        ['ffprobe', '-v', 'error', '-show_packets', '-of', 'json', str(path)],
        capture_output=True, text=True, timeout=60,
    )
    check_media_command(result, 'Full media timeline probe')
    return inspect_timeline(probe, json.loads(result.stdout).get('packets', []), duration)
