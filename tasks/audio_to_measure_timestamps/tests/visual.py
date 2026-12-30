import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess
import tempfile
import time

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from checks import InvalidSubmission
from continuity import scan_video

BATCH_SIZE = 16


def observation_times(expected, duration):
    return [(second + min(.12, (following - second) * .25),
             second + (following - second) * .70)
            for second, following in zip(expected, expected[1:] + [duration])]


def extract_observations(video, selections, destination):
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    destination = Path(tempfile.mkdtemp(prefix='extract-', dir=destination))
    indices = sorted({frame for group in selections for frame in group})
    selection = '+'.join(f'eq(n\\,{index})' for index in indices)
    filters = 'select=' + selection + ',scale=1280:960:force_original_aspect_ratio=decrease'
    command = ['ffmpeg', '-nostdin', '-v', 'error', '-threads', '2', '-i', str(video),
               '-an', '-filter_threads', '2', '-vf', filters, '-vsync', '0', '-threads', '2', '-compression_level', '1',
               '-y', str(destination / 'frame-%05d.png')]
    result = subprocess.run(command, capture_output=True, text=True, timeout=360)
    if result.returncode or result.stderr.strip():
        raise RuntimeError(f'Verifier evidence extraction failed ({result.returncode}): {result.stderr[-3000:]}')
    files = {}
    for ordinal, index in enumerate(indices, 1):
        path = destination / f'frame-{ordinal:05d}.png'
        with path.open('rb') as handle:
            if not handle.read(1):
                raise RuntimeError('Empty verifier evidence frame')
        files[index] = path
    return [[files[frame] for frame in group] for group in selections]


def uniform_frame(path):
    with Image.open(path) as image:
        return all(low == high for low, high in image.convert('RGB').getextrema())


def cursor_region(image):
    pixels = np.asarray(image.convert('RGB')).astype(np.int16)
    red = (pixels[:, :, 0] > 110) & (pixels[:, :, 0] > pixels[:, :, 1] * 1.35) & (pixels[:, :, 0] > pixels[:, :, 2] * 1.25)
    counts = red.sum(axis=0)
    column = int(np.argmax(counts))
    if counts[column] < max(12, image.height * .025):
        return None
    rows = np.flatnonzero(red[:, max(0, column - 2):column + 3].any(axis=1))
    runs = np.split(rows, np.flatnonzero(np.diff(rows) > 7) + 1)
    longest = max(runs, key=len)
    if len(longest) < max(12, image.height * .025):
        return None
    return column, int(longest[0]), int(longest[-1])


def candidate_crop(path):
    image = Image.open(path).convert('RGB')
    cursor = cursor_region(image)
    if cursor is None:
        return image
    column, top, bottom = cursor
    height = bottom - top + 1
    if height > image.height * .7:
        return image
    return image.crop((max(0, column - height * .6), max(0, top - height * .35),
                       min(image.width, column + height * 3.5), min(image.height, bottom + height * .35)))


def reference_crop(index, score_map, assets):
    measure = score_map['measures'][index]
    image = Image.open(assets / f'page-{measure["page"]:02d}.png').convert('RGB')
    height = measure['bottom'] - measure['top']
    left = max(0, measure['left'] - height * .4)
    top = max(0, measure['top'] - height * .3)
    right = min(image.width, max(measure['right'] + 20, measure['left'] + height * 2.5))
    bottom = min(image.height, measure['bottom'] + height * .3)
    image = image.crop((left, top, right, bottom))
    overlay = Image.new('RGBA', image.size)
    ImageDraw.Draw(overlay).rectangle((measure['left'] - left, measure['top'] - top,
                                      measure['right'] - left, measure['bottom'] - top), fill=(30, 140, 240, 42))
    return Image.alpha_composite(image.convert('RGBA'), overlay).convert('RGB')


def fit_panel(image, width=600, height=320):
    image = image.copy()
    image.thumbnail((width, height), Image.Resampling.LANCZOS)
    panel = Image.new('RGB', (width, height), 'white')
    panel.paste(image, ((width - image.width) // 2, (height - image.height) // 2))
    return panel


def make_card(index, candidates, reference, destination):
    panels = [('REFERENCE expected measure', reference), *candidates]
    card = Image.new('RGB', (1800, 355 * ((len(panels) + 2) // 3)), 'white')
    font = ImageFont.truetype('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf', 18)
    for position, (label, image) in enumerate(panels):
        left, top = position % 3 * 600, position // 3 * 355
        card.paste(fit_panel(image), (left, top + 35))
        ImageDraw.Draw(card).text((left + 8, top + 7), f'{index + 1}: {label}', fill='black', font=font)
    card.save(destination)


def prepare_card(index, paths, seconds, expected, score_map, assets, evidence):
    path = evidence / f'measure-{index + 1:04d}.jpg'
    candidates = []
    for second, candidate in zip(seconds, paths):
        phase = 'INTRO' if second < expected[0] else 'CANDIDATE'
        if phase != 'INTRO' and any(abs(second - boundary) <= .1 for boundary in expected[index:index + 2]):
            phase = 'BAR TRANSITION'
        candidates.append((f'{phase} {second:.3f}s', candidate_crop(candidate)))
    make_card(index, candidates, reference_crop(index, score_map, assets), path)
    return str(path.resolve())


def prepare_visual_evidence(video, expected, duration, assets, evidence):
    assets, evidence = Path(assets), Path(evidence)
    score_map = json.loads((assets / 'score-map.json').read_text())
    if len(score_map['measures']) != len(expected):
        raise RuntimeError('Trusted score index and reference count disagree')
    observations = observation_times(expected, duration)
    started = time.monotonic()
    selections, timestamps, continuity = scan_video(video, expected, duration, observations, evidence)
    scanned = time.monotonic()
    frames = extract_observations(video, selections, evidence / 'frames')
    if len(frames) != len(expected) or not all(frames):
        raise RuntimeError('Missing verifier frame evidence')
    # Reject only unambiguous flat fills here. Thin strokes and different
    # engravings still receive the full per-measure visual review.
    if all(uniform_frame(path) for path in {path for group in frames for path in group}):
        raise InvalidSubmission('All sampled video frames are blank')
    extracted = time.monotonic()
    with ThreadPoolExecutor(max_workers=4) as executor:
        pending = [executor.submit(prepare_card, index, paths, continuity['measures'][index]['selected_seconds'],
                                   expected, score_map, assets, evidence) for index, paths in enumerate(frames)]
        cards = [future.result() for future in pending]
    batches = [cards[offset:offset + BATCH_SIZE] for offset in range(0, len(cards), BATCH_SIZE)]
    details = {'measures_covered': len(expected), 'observations_per_measure': [len(group) for group in selections],
               'observations': [measure['selected_seconds'] for measure in continuity['measures']], 'batches': len(batches),
               'native_frames_scanned': continuity['native_frames_scanned'], 'excluded': continuity['excluded'],
               'cursor_absence_seconds': continuity['cursor_absence_seconds'],
               'low_contrast_seconds': continuity['low_contrast_seconds'],
               'scan_seconds': scanned - started, 'frame_extraction_seconds': extracted - scanned,
               'card_render_seconds': time.monotonic() - extracted,
               'resolution': '1280x960 maximum input; 600x320 panels, at most nine panels per card'}
    (evidence / 'coverage.json').write_text(json.dumps(details, indent=2))
    return batches
