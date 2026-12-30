import json
from io import BytesIO
import math
import os
from pathlib import Path
import re
import subprocess

from PIL import Image, ImageDraw, UnidentifiedImageError


STAGES = (
    'Source model comparison, both release pairs and native SQL generation',
    'Actual MySQL installation or upgrade, event replay and recovery',
    'Dual-time history, graduation assignment and concurrency checks',
    'Verification run and populated-database maintenance update',
)
MAX_GROUPS = 4
DIRECT_IMAGES = 12
VIDEO_INTERVALS = 32
SCENE_INTERVALS = 8


def media_command(command):
    result = subprocess.run(command, capture_output=True, timeout=180)
    if result.returncode:
        message = result.stderr.decode('utf-8', 'replace')
        if re.search(r'Invalid data found|moov atom not found|Invalid NAL unit|Error while decoding|corrupt decoded frame|does not contain any stream|Invalid argument.*input', message, re.I):
            return None, message[-2000:]
        raise RuntimeError('Visual inspection tool failed: ' + message[-4000:])
    return result, None


def normalize_image(source, target):
    try:
        with Image.open(source) as image:
            image.thumbnail((1800, 1400))
            save_image(image.convert('RGB'), target, 524288)
    except (UnidentifiedImageError, Image.DecompressionBombError) as error:
        return str(error)
    except OSError as error:
        if error.errno is not None:
            raise
        return str(error)
    return None


def save_image(image, target, limit):
    for quality in (85, 70, 55, 40):
        buffer = BytesIO()
        image.save(buffer, format='JPEG', quality=quality)
        if buffer.tell() <= limit:
            target.write_bytes(buffer.getvalue())
            return
    while buffer.tell() > limit:
        image = image.resize((max(1, image.width * 9 // 10), max(1, image.height * 9 // 10)))
        buffer = BytesIO()
        image.save(buffer, format='JPEG', quality=55)
    target.write_bytes(buffer.getvalue())


def video_frames(source, directory):
    result, problem = media_command(['ffprobe', '-v', 'error', '-select_streams', 'v:0',
        '-show_entries', 'format=duration:stream=duration', '-of', 'json', str(source)])
    if problem:
        return [], problem
    metadata = json.loads(result.stdout)
    durations = [entry.get('duration') for entry in metadata.get('streams', [])]
    durations.append(metadata.get('format', {}).get('duration'))
    duration = next((float(value) for value in durations if value not in (None, 'N/A')), 0)
    if not math.isfinite(duration) or duration <= 0 or not metadata.get('streams'):
        return [], 'No readable finite-duration video stream'
    frames = []
    windows = [(f'timeline_{position}', duration * position / VIDEO_INTERVALS,
                min(10.0, duration * (1 - position / VIDEO_INTERVALS)), 1, 'null') for position in range(VIDEO_INTERVALS)]
    for position in range(SCENE_INTERVALS):
        windows.append((f'scene_{position}', duration * position / SCENE_INTERVALS,
                        min(10.0, duration / SCENE_INTERVALS), 2, 'select=gt(scene\\,0.08)'))
    for label, start, span, maximum, selection in windows:
        target = directory / (label + '_%03d.jpg')
        command = ['ffmpeg', '-hide_banner', '-loglevel', 'info', '-threads', '1', '-filter_threads', '1', '-ss', str(start),
                   '-i', str(source), '-t', str(span), '-an', '-vf',
                   selection + ',scale=1800:1400:force_original_aspect_ratio=decrease,format=yuvj420p,showinfo',
                   '-vsync', 'vfr', '-frames:v', str(maximum), '-threads', '1', '-q:v', '3', '-y', str(target)]
        result, problem = media_command(command)
        if problem:
            return [], problem
        times = [float(value) for value in re.findall(r'\bn:\s*\d+\s+pts:.*?pts_time:([\d.eE+-]+)',
                                                      result.stderr.decode('utf-8', 'replace'))]
        outputs = sorted(directory.glob(label + '_*.jpg'))
        if len(times) < len(outputs):
            raise RuntimeError('ffmpeg frame provenance missing from showinfo')
        frames.extend({'image': str(path), 'time_seconds': start + stamp, 'selection': label}
                      for path, stamp in zip(outputs, times))
        for path in outputs:
            problem = normalize_image(path, path)
            if problem:
                raise RuntimeError('Verifier-produced video frame is unreadable: ' + problem)
    if not frames:
        return [], 'Video contains no decodable frames'
    frames.sort(key=lambda frame: (frame['time_seconds'], frame['selection']))
    return frames, None


def collect_visuals(index, root, work):
    from audit import safe_path

    work.mkdir(parents=True, exist_ok=True)
    frames, failures = [], []
    for number, name in enumerate(index.get('visuals', [])):
        source = safe_path(root, name)
        if not source.is_file():
            failures.append({'path': name, 'missing': True})
            continue
        directory = work / str(number)
        directory.mkdir(exist_ok=True)
        if source.suffix.lower() == '.mp4':
            decoded, problem = video_frames(source, directory)
        else:
            target = directory / 'image.jpg'
            problem = normalize_image(source, target)
            decoded = [] if problem else [{'image': str(target), 'selection': 'complete screenshot'}]
        if problem:
            failures.append({'path': name, 'decode_error': problem})
        for frame in decoded:
            frames.append(dict(frame, id=len(frames), source=name, source_position=number))
    manifest = {'frames': frames, 'failures': failures,
                'policy': 'Every indexed screenshot is represented, in order. Each video has 32 seeks spanning its full duration plus up to two scene-change frames in the first ten seconds of each of eight time windows. All decoded frames enter grouped overviews; no screenshot is discarded by positional sampling. Media is normalized to at most 1800x1400 and 512 KiB per detailed image; each overview is at most 1 MiB.'}
    (work / 'manifest.json').write_text(json.dumps(manifest, indent=2))
    return manifest


def contact_sheet(frames, target):
    columns = max(1, math.ceil(math.sqrt(len(frames))))
    width = max(32, min(640, 4096 // columns))
    height = max(32, int(width * 0.75))
    sheet = Image.new('RGB', (columns * width, math.ceil(len(frames) / columns) * height), 'white')
    draw = ImageDraw.Draw(sheet)
    for number, frame in enumerate(frames):
        left, top = (number % columns) * width, (number // columns) * height
        with Image.open(frame['image']) as image:
            image.thumbnail((width - 4, height - 22))
            sheet.paste(image, (left + 2, top + 20))
        label = str(frame['id'])
        if 'time_seconds' in frame:
            label += f" @ {frame['time_seconds']:.2f}s"
        draw.text((left + 3, top + 3), label, fill='black')
    save_image(sheet, target, 1048576)


def locate_group(frames, overview, record):
    from auxiliary_records import judge_auxiliary

    judge_auxiliary(record, record.stem, files=[str(overview)],
        prompt=('Locate visual evidence, not a score. The contact sheet represents EVERY image/frame in this group, '
                'in operation/time order. Numeric labels are frame IDs, not claimed stage IDs. '
                'Return your entire reasoning as JSON {"stages":{"1":[ids],"2":[ids],"3":[ids],"4":[ids]},'
                '"notes":"brief observations"}. For EACH stage select at most TWO frames with the strongest '
                'complementary operation/result evidence for full-resolution inspection, including plausible frames '
                'whose small text needs zoom. A frame can serve several stages. An empty list is valid if no plausible '
                'frame is visible. Do not require a particular screenshot count/layout or infer authenticity from captions. '
                'This extraction does not decide A1. Stages: ' + json.dumps(dict(enumerate(STAGES, 1))) +
                '\nAvailable IDs: ' + json.dumps([frame['id'] for frame in frames])),
        rubric={'located': {'score': 1, 'description': 'Plausible locations returned for full-resolution review; not a Task reward.'},
                'none_visible': {'score': 0, 'description': 'No plausible stage is visible in this group; return four empty lists. This is not a Task score and all overviews still reach A1.'}})
    response = json.loads(json.loads(record.read_text())['criteria'][0]['reasoning'])
    available = {frame['id'] for frame in frames}
    selected = []
    for stage in ('1', '2', '3', '4'):
        locations = response['stages'][stage]
        if not isinstance(locations, list) or len(locations) > 2 or any(type(value) is not int or value not in available for value in locations):
            raise RuntimeError('Visual location Judge returned invalid frame IDs')
        selected.extend(locations)
    return set(selected), response


def select_visuals(index, root, work, locator=locate_group):
    manifest = collect_visuals(index, root, work)
    frames = manifest['frames']
    selected = {frame['id'] for frame in frames}
    overviews, groups = [], []
    if len(frames) > DIRECT_IMAGES:
        selected = set()
        group_size = math.ceil(len(frames) / MAX_GROUPS)
        for number, start in enumerate(range(0, len(frames), group_size)):
            group = frames[start:start + group_size]
            overview = work / f'overview_{number}.jpg'
            contact_sheet(group, overview)
            located, response = locator(group, overview, work / f'locations_{number}.json')
            selected.update(located)
            overviews.append(str(overview))
            groups.append({'overview': str(overview), 'frame_ids': [frame['id'] for frame in group], 'location_review': response})
    selected_frames = [frame for frame in frames if frame['id'] in selected]
    paths = [frame['image'] for frame in selected_frames]
    details = {'policy': manifest['policy'], 'total_decoded_frames': len(frames), 'groups': groups,
               'selected_frames': selected_frames,
               'review_contract': 'Overview location reviews are not verdicts. Judge the selected full-resolution images together with ALL group overviews, provenance, documents and independent operations. Do not treat an unselected frame as missing from the delivery.'}
    (work / 'selection.json').write_text(json.dumps(details, indent=2))
    return paths + overviews, manifest['failures'], details
