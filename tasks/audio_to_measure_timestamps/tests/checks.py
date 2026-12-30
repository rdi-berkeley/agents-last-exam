import json
import math
from pathlib import Path
import re
import stat
import subprocess
import wave

import numpy as np


class InvalidSubmission(ValueError):
    pass


def require_candidate_file(path):
    path = Path(path)
    try:
        metadata = path.stat()
    except FileNotFoundError as error:
        raise InvalidSubmission(f'{path.name} is missing') from error
    if not stat.S_ISREG(metadata.st_mode):
        raise InvalidSubmission(f'{path.name} is not a regular file')
    return metadata


def check_media_command(result, operation):
    if not result.returncode and not result.stderr.strip():
        return
    stderr = result.stderr.decode(errors='replace') if isinstance(result.stderr, bytes) else result.stderr
    detail = stderr[-3000:]
    environment_errors = ('permission denied', 'no space left', 'input/output error',
                          'cannot allocate memory', 'resource temporarily unavailable',
                          'unknown decoder', 'decoder not found', 'no such filter',
                          'unrecognized option', 'error while opening encoder',
                          'error initializing', 'error loading shared libraries')
    malformed_media = ('invalid data found when processing input', 'moov atom not found',
                       'error while decoding stream', 'invalid nal unit', 'corrupt decoded frame',
                       'header damaged', 'partial file', 'packet corrupt', 'invalid pcm packet',
                       'invalid size', 'invalid chunk', 'error reading header')
    lowered = stderr.lower()
    if result.returncode < 0 or any(message in lowered for message in environment_errors):
        raise RuntimeError(f'{operation} environment failure ({result.returncode}): {detail}')
    if any(message in lowered for message in malformed_media):
        raise InvalidSubmission(f'{operation}: malformed candidate media: {detail}')
    raise RuntimeError(f'{operation} failed for an unclassified reason ({result.returncode}): {detail}')


def reference_times(path):
    rows = [line.split() for line in Path(path).read_text().splitlines() if line.strip()]
    times = [float(row[1]) for row in rows]
    assert [int(row[0]) for row in rows] == list(range(1, len(times) + 1))
    assert all(math.isfinite(value) for value in times)
    assert all(right > left for left, right in zip(times, times[1:]))
    return times


def read_measures(path, expected_count, duration):
    path = Path(path)
    if require_candidate_file(path).st_size > 1024 * 1024:
        raise InvalidSubmission('The timestamp file cannot be the required two-column measure list')
    try:
        text = path.read_text(encoding='utf-8-sig')
    except UnicodeError as error:
        raise InvalidSubmission('measures.txt is not UTF-8 text') from error
    lines = [line for line in text.splitlines() if line.strip()]
    if len(lines) != expected_count:
        raise InvalidSubmission(f'Expected {expected_count} measure rows; found {len(lines)}')
    times = []
    for index, line in enumerate(lines, 1):
        match = re.fullmatch(r'\s*([0-9]+)\s+([0-9]+\.[0-9]{3})\s*', line)
        if not match or (match[1].lstrip('0') or '0') != str(index):
            raise InvalidSubmission(f'Invalid number or timestamp format at row {index}')
        value = float(match[2])
        if not math.isfinite(value) or not 0 <= value < duration:
            raise InvalidSubmission(f'Timestamp at row {index} is outside the recording')
        if times and value <= times[-1]:
            raise InvalidSubmission(f'Timestamps are not strictly increasing at row {index}')
        times.append(value)
    return times


def timing_score(actual, expected):
    if len(actual) != len(expected) or not actual:
        raise ValueError('Timing inputs must have the same nonzero length')
    if not all(math.isfinite(value) for value in [*actual, *expected]):
        raise ValueError('Timing inputs must be finite')
    errors = [abs(candidate - reference) for candidate, reference in zip(actual, expected)]
    credits = [max(0.0, min(1.0, (0.500 - error) / 0.450)) for error in errors]
    return sum(credits) / len(credits), errors


def wav_duration(path):
    with wave.open(str(path)) as recording:
        return recording.getnframes() / recording.getframerate()


def media_probe(path):
    require_candidate_file(path)
    result = subprocess.run(
        ['ffprobe', '-v', 'error', '-show_format', '-show_streams', '-of', 'json', str(path)],
        capture_output=True, text=True, timeout=45,
    )
    check_media_command(result, 'Media probe')
    return json.loads(result.stdout)


def check_media_metadata(probe, duration):
    container = probe.get('format', {})
    if 'mp4' not in container.get('format_name', '').split(','):
        raise InvalidSubmission('The video is not an MP4 container')
    if container.get('tags', {}).get('major_brand', '').strip() == 'qt':
        raise InvalidSubmission('QuickTime MOV is not the requested MP4 format')
    try:
        length = float(container['duration'])
    except (KeyError, TypeError, ValueError) as error:
        raise InvalidSubmission('No usable video duration') from error
    if not math.isfinite(length) or length <= 0:
        raise InvalidSubmission('Invalid container duration')
    streams = probe.get('streams', [])
    videos = [stream for stream in streams if stream.get('codec_type') == 'video'
              and not stream.get('disposition', {}).get('attached_pic')]
    if not videos or any(int(videos[0].get(key, 0)) < 1 for key in ['width', 'height']):
        raise InvalidSubmission('No decodable video stream')
    if 'duration' in videos[0]:
        try:
            video_duration = float(videos[0]['duration'])
        except (ValueError, TypeError) as error:
            raise InvalidSubmission('Invalid video stream duration') from error
        if not math.isfinite(video_duration) or video_duration <= 0:
            raise InvalidSubmission('Invalid video stream duration')
    if not any(stream.get('codec_type') == 'audio' for stream in streams):
        raise InvalidSubmission('No audio stream')
    return length


def decode_check(path):
    result = subprocess.run(
        ['ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-threads', '2', '-i', str(path),
         '-map', '0:v:0', '-map', '0:a:0', '-threads', '2', '-f', 'null', '-'],
        capture_output=True, text=True, timeout=450,
    )
    check_media_command(result, 'Full media decode')


def audio_samples(path, start, duration=4.0):
    result = subprocess.run(
        ['ffmpeg', '-nostdin', '-v', 'error', '-threads', '2', '-ss', f'{start:.6f}',
         '-i', str(path), '-t', str(duration), '-vn', '-ac', '1', '-ar', '8000',
         '-f', 'f32le', '-'], capture_output=True, timeout=35,
    )
    check_media_command(result, 'Audio decode')
    return np.frombuffer(result.stdout, dtype='<f4').astype(np.float64)


def aligned_correlation(actual, expected, tolerance_samples=640):
    count = min(len(actual), len(expected))
    if count < 128 or abs(len(actual) - len(expected)) > tolerance_samples:
        return 0.0
    actual = actual[:count] - np.mean(actual[:count])
    expected = expected[:count] - np.mean(expected[:count])
    denominator = np.linalg.norm(actual) * np.linalg.norm(expected)
    if denominator < 1e-10:
        return 0.0
    fft_size = 1 << (2 * count - 1).bit_length()
    correlations = np.fft.irfft(
        np.fft.rfft(actual, fft_size) * np.conj(np.fft.rfft(expected, fft_size)), fft_size,
    ) / denominator
    eligible = np.concatenate([correlations[:tolerance_samples + 1], correlations[-tolerance_samples:]])
    return float(min(1.0, np.max(np.abs(eligible))))


def audio_match(video, recording, duration, padding_seconds=0):
    actual = audio_track(video, duration)
    try:
        expected = audio_track(recording, duration)
    except InvalidSubmission as error:
        raise RuntimeError('Trusted reference audio could not be decoded') from error
    tail = check_audio_padding(actual, expected, padding_seconds)
    score, details = audio_block_scores(actual, expected)
    details[-1]['decoded_tail'] = tail
    return score, details


def check_audio_padding(actual, expected, padding_seconds, sample_rate=48000):
    tail = actual[len(expected):]
    seconds = len(tail) / sample_rate
    level = float(np.sqrt(np.max(np.mean(tail ** 2, axis=0)))) if len(tail) else 0.0
    window = max(1, round(padding_seconds * sample_rate))
    boundary = actual[max(0, len(expected) - window):len(expected)]
    boundary_level = float(np.sqrt(np.max(np.mean(boundary ** 2, axis=0)))) if len(boundary) else 0.0
    allowed_level = max(4e-5, 2 * boundary_level)
    if seconds > padding_seconds + 1 / sample_rate:
        raise InvalidSubmission('Decoded audio extends beyond its encoder-padding allowance')
    if level > allowed_level:
        raise InvalidSubmission(f'Extra audible content follows the original recording ({level:.6g} RMS)')
    return {'seconds': seconds, 'rms': level, 'allowed_seconds': padding_seconds,
            'boundary_rms': boundary_level, 'allowed_rms': allowed_level}


def audio_track(path, duration):
    probe = media_probe(path)
    streams = [stream for stream in probe.get('streams', []) if stream.get('codec_type') == 'audio']
    if not streams:
        raise InvalidSubmission('No audio stream')
    channels = int(streams[0]['channels'])
    result = subprocess.run(
        ['ffmpeg', '-nostdin', '-v', 'error', '-threads', '2', '-i', str(path),
         '-t', f'{duration + 1:.6f}', '-map', '0:a:0', '-vn', '-ar', '48000', '-f', 'f32le', '-'],
        capture_output=True, timeout=150,
    )
    check_media_command(result, 'Continuous audio decode')
    samples = np.frombuffer(result.stdout, dtype='<f4').reshape(-1, channels)
    if len(samples) >= round((duration + 1) * 48000) - 1:
        raise InvalidSubmission('Audio exceeds the bounded full-span inspection window')
    return samples


def channel_metrics(actual, expected, sample_rate):
    count = min(len(actual), len(expected))
    if count < 128:
        return 0.0, 1.0, 0.0
    candidate = actual[:count].astype(np.float64)
    reference = expected[:count].astype(np.float64)
    candidate -= candidate.mean()
    reference -= reference.mean()
    fft_size = 1 << (2 * count - 1).bit_length()
    correlations = np.fft.irfft(np.fft.rfft(candidate, fft_size)
                               * np.conj(np.fft.rfft(reference, fft_size)), fft_size)
    tolerance = min(round(sample_rate * .08), count // 4)
    eligible = np.concatenate([correlations[-tolerance:], correlations[:tolerance + 1]])
    lag = int(np.argmax(np.abs(eligible))) - tolerance
    if lag > 0:
        candidate, reference = candidate[lag:], reference[:-lag]
    elif lag < 0:
        candidate, reference = candidate[:lag], reference[-lag:]
    reference_energy = float(np.dot(reference, reference))
    if reference_energy < 1e-12:
        return 0.0, 1.0, lag / sample_rate
    gain = float(np.dot(candidate, reference) / reference_energy)
    residual = candidate - gain * reference
    signal_energy = gain * gain * reference_energy
    distortion = float(np.dot(residual, residual) / max(signal_energy, 1e-12))
    return abs(gain), distortion, lag / sample_rate


def audio_block_scores(actual, expected, sample_rate=48000):
    if not len(expected):
        raise RuntimeError('Trusted reference audio decoded to no samples')
    actual = np.asarray(actual).reshape(len(actual), -1) if len(actual) else np.empty((0, 1))
    expected = np.asarray(expected).reshape(len(expected), -1)
    results = []
    matched = 0
    for offset in range(0, len(expected), sample_rate):
        reference = expected[offset:offset + sample_rate]
        candidate = actual[offset:offset + len(reference)]
        reference_rms = float(np.sqrt(np.max(np.mean(reference ** 2, axis=0))))
        candidate_levels = np.sqrt(np.mean(candidate ** 2, axis=0)) if len(candidate) else np.zeros(actual.shape[1])
        candidate_rms = float(np.max(candidate_levels))
        complete = len(candidate) >= len(reference) - round(sample_rate * .002)
        if reference_rms < 1e-5:
            passed = complete and candidate_rms < 4e-5
            gain, distortion, lag = None, None, None
        else:
            templates = [reference[:, 0]]
            for template in [*reference.T[1:], reference.mean(axis=1)]:
                if not any(np.array_equal(template, existing) for existing in templates):
                    templates.append(template)
            metrics = [min((channel_metrics(candidate[:, channel], template, sample_rate)
                            for template in templates), key=lambda item: item[1])
                       for channel, level in enumerate(candidate_levels) if level >= max(1e-9, reference_rms * .001)]
            gain = min((item[0] for item in metrics), default=0.0)
            distortion = max((item[1] for item in metrics), default=1.0)
            lag = max((abs(item[2]) for item in metrics), default=0.0)
            passed = complete and bool(metrics) and gain >= .1 and distortion <= .1
        matched += len(reference) * passed
        results.append({'start': offset / sample_rate, 'seconds': len(reference) / sample_rate,
                        'minimum_gain': gain, 'maximum_residual_ratio': distortion,
                        'maximum_lag_seconds': lag, 'candidate_rms': candidate_rms,
                        'passed': bool(passed)})
    score = matched / len(expected)
    return score, results


def audio_record_details(details):
    columns = ['start', 'seconds', 'minimum_gain', 'maximum_residual_ratio',
               'maximum_lag_seconds', 'candidate_rms', 'passed']
    rows = [[round(block[column], 6) if block[column] is not None else None
             for column in columns[:-1]] + [block['passed']] for block in details]
    return {'columns': columns, 'blocks': rows,
            'decoded_tail': details[-1].get('decoded_tail') if details else None}


def sample_groups(count):
    if count < 3:
        raise ValueError('At least three reference measures are needed')
    return [list(range(round(group * (count - 3) / 5), round(group * (count - 3) / 5) + 3))
            for group in range(6)]


def extract_frame(video, second, destination):
    result = subprocess.run(
        ['ffmpeg', '-nostdin', '-v', 'error', '-threads', '2', '-ss', f'{second:.6f}',
         '-i', str(video), '-frames:v', '1', '-vf',
         'scale=1600:1200:force_original_aspect_ratio=decrease', '-threads', '1',
         '-y', str(destination)], capture_output=True, text=True, timeout=40,
    )
    if result.returncode:
        raise RuntimeError(f'Verifier frame extraction failed ({result.returncode}): {result.stderr[-3000:]}')
    with Path(destination).open('rb') as handle:
        if not handle.read(1):
            raise RuntimeError('Verifier frame extraction produced an empty evidence file')
