import io
import os
from pathlib import Path
import re
import selectors
import stat
import subprocess
import tempfile
import time


class CandidateError(ValueError):
    pass


def ordinary_path(root, relative):
    candidate = Path(root)
    parts = Path(relative).parts
    for index in range(len(parts) + 1):
        if index:
            candidate = candidate / parts[index - 1]
        try:
            mode = candidate.lstat().st_mode
        except (FileNotFoundError, NotADirectoryError):
            return False
        expected = stat.S_ISREG if index == len(parts) else stat.S_ISDIR
        if not expected(mode):
            return False
    return True


def read_candidate(root, relative, limit):
    if not ordinary_path(root, relative):
        raise CandidateError('Missing or non-regular candidate file')
    path = root / relative
    try:
        if path.stat().st_size > limit:
            raise CandidateError(f'Candidate file exceeds {limit} bytes')
        with path.open('rb') as stream:
            content = stream.read(limit + 1)
    except (FileNotFoundError, NotADirectoryError) as error:
        raise CandidateError('Candidate file is missing') from error
    if len(content) > limit:
        raise CandidateError(f'Candidate file exceeds {limit} bytes')
    return content


def read_image(root, relative, dimensions):
    from PIL import Image, UnidentifiedImageError

    content = read_candidate(root, relative, 25_000_000)
    try:
        with Image.open(io.BytesIO(content)) as image:
            if image.format != 'PNG' or image.size != dimensions:
                raise CandidateError('Not a native-resolution PNG')
            image.verify()
        with Image.open(io.BytesIO(content)) as image:
            has_alpha = 'A' in image.getbands() or 'transparency' in image.info
            if has_alpha and image.convert('RGBA').getchannel('A').getextrema() != (255, 255):
                raise CandidateError('Source observations must be opaque')
            return image.convert('RGB')
    except OSError as error:
        message = str(error)
        malformed = isinstance(error, UnidentifiedImageError)
        if type(error) is OSError and error.errno is None:
            content_errors = {'Truncated File Read', 'truncated PNG file', 'image file is truncated'}
            content_errors.update(f'{Image.core.getcodecstatus(code)} when reading image file'
                                  for code in (-1, -2, -3))
            malformed = message in content_errors or bool(re.fullmatch(
                r'image file is truncated \(\d+ bytes not processed\)', message))
        if error.errno is not None or not malformed:
            raise
        raise CandidateError(f'Invalid PNG content: {error}') from error
    except (ValueError, SyntaxError, Image.DecompressionBombError) as error:
        raise CandidateError(f'Invalid PNG content: {error}') from error


def compare_pixels(actual, expected, dimensions, rubric):
    from PIL import ImageChops, ImageStat

    if actual.tobytes() == expected.tobytes():
        return {'mean_absolute_error': 0.0, 'fraction_channels_difference_above_4': 0.0,
                'valid_source_frame': True}
    with ImageChops.difference(actual, expected) as difference:
        mean_error = sum(ImageStat.Stat(difference).mean) / 3
        histogram = difference.histogram()
    bad_fraction = sum(sum(histogram[channel * 256 + 5:(channel + 1) * 256])
                       for channel in range(3)) / (dimensions[0] * dimensions[1] * 3)
    return {'mean_absolute_error': mean_error,
            'fraction_channels_difference_above_4': bad_fraction,
            'valid_source_frame': mean_error <= rubric['image_mean_absolute_error_max']
            and bad_fraction <= rubric['image_fraction_channels_difference_above_4_max']}


def selection_expression(frames):
    ranges = []
    for frame in frames:
        if ranges and frame == ranges[-1][1] + 1:
            ranges[-1][1] = frame
        else:
            ranges.append([frame, frame])

    def branch(start, end):
        if end - start == 1:
            lower, upper = ranges[start]
            if lower == upper:
                return f'eq(n\\,{lower})'
            return f'between(n\\,{lower}\\,{upper})'
        middle = (start + end) // 2
        return (f'if(lt(n\\,{ranges[middle][0]})\\,'
                f'{branch(start, middle)}\\,{branch(middle, end)})')

    return branch(0, len(ranges))


def read_exact(stream, size, deadline):
    content = bytearray()
    with selectors.DefaultSelector() as selector:
        selector.register(stream, selectors.EVENT_READ)
        while len(content) < size:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not selector.select(remaining):
                raise TimeoutError('Source decoder exceeded its wall-time limit')
            block = os.read(stream.fileno(), min(1024 * 1024, size - len(content)))
            if not block:
                raise RuntimeError('Source decoder returned an incomplete frame')
            content.extend(block)
    return bytes(content)


def decode_frames(video, frames, dimensions, timeout=900):
    from PIL import Image

    frames = sorted(set(frames))
    if not frames:
        return
    if any(type(frame) is not int or frame < 0 for frame in frames):
        raise ValueError('Invalid source frame request')
    with tempfile.TemporaryDirectory(prefix='cua-verify-') as directory:
        selection = Path(directory) / 'select.txt'
        selection.write_text('select=' + selection_expression(frames))
        with tempfile.TemporaryFile() as errors:
            process = subprocess.Popen([
                'ffmpeg', '-v', 'error', '-nostdin', '-threads', '2', '-i', str(video),
                '-map', '0:v:0', '-filter_threads', '1', '-filter_script:v', str(selection),
                '-vsync', '0', '-frames:v', str(len(frames)), '-pix_fmt', 'rgb24',
                '-threads', '1', '-f', 'rawvideo', '-'],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=errors, bufsize=0)
            deadline = time.monotonic() + timeout
            try:
                for frame in frames:
                    pixels = read_exact(process.stdout, dimensions[0] * dimensions[1] * 3, deadline)
                    with Image.frombytes('RGB', dimensions, pixels) as image:
                        yield frame, image
                status = process.wait(timeout=max(0.01, deadline - time.monotonic()))
                if status:
                    errors.seek(0)
                    raise RuntimeError(f'Source decoder exited {status}: '
                                       + errors.read(8192).decode('utf-8', errors='replace'))
            finally:
                if process.poll() is None:
                    process.kill()
                process.wait()
                process.stdout.close()


def inspect_observations(data, output, video, manifest, rubric, decoder=decode_frames):
    dimensions = (manifest['width'], manifest['height'])
    by_frame = {}
    for index, step in enumerate(data['steps']):
        by_frame.setdefault(step['observation_frame'], {}).setdefault(step['observation'], []).append(index)
    checks = [None] * len(data['steps'])
    frames = sorted(by_frame)
    decoded = decoder(video, frames, dimensions)
    try:
        for position, (frame, expected) in enumerate(decoded):
            if position >= len(frames) or frame != frames[position] or expected.size != dimensions:
                raise RuntimeError('Source decoder returned unexpected frame mapping or dimensions')
            for relative, indices in by_frame[frame].items():
                try:
                    with read_image(output, Path(relative), dimensions) as actual:
                        result = compare_pixels(actual, expected, dimensions, rubric)
                except CandidateError as error:
                    result = {'valid_source_frame': False, 'error': str(error)[:240]}
                for index in indices:
                    checks[index] = {**result, 'observation_frame': frame, 'prediction_indices': [index]}
    finally:
        decoded.close()
    if any(check is None for check in checks):
        raise RuntimeError('Source decoder did not cover every requested observation')
    return checks
