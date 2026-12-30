"""Score physical joints from the submitted rigids and check reopenable native stacks."""

import csv
import errno
import math

import cv2
import numpy as np
import tifffile
from PIL import Image
from shapely.geometry import Polygon


Image.MAX_IMAGE_PIXELS = None


def get_submitted(csv_path, inputs):
    placements = {}
    seen = set()
    if not csv_path.exists():
        return placements
    try:
        source = csv_path.open(encoding='utf-8-sig', newline='')
    except (FileNotFoundError, IsADirectoryError):
        return placements
    try:
        with source:
            reader = csv.DictReader(source)
            for row in reader:
                try:
                    key = row['plate'], row['sherd']
                    if key[0] not in inputs or key[1] not in inputs[key[0]]:
                        continue
                    # A row counts even if a coordinate is blank or invalid.
                    if key in seen:
                        placements.pop(key, None)
                        continue
                    seen.add(key)
                    point = np.array([float(row['center_x_px']), float(row['center_y_px']),
                                      math.radians(float(row['clockwise_deg']))])
                except (ValueError, KeyError, TypeError):
                    continue
                if np.all(np.isfinite(point)):
                    placements[key] = point
    except (UnicodeError, csv.Error):
        return {}
    return placements


def rotation(angle):
    cosine, sine = math.cos(angle), math.sin(angle)
    return np.array([[cosine, -sine], [sine, cosine]])


def load_outline(path):
    with Image.open(path) as source:
        alpha = np.asarray(source.getchannel('A'))
    perimeter = cv2.findContours(np.uint8(alpha >= 128), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]
    main = max(perimeter, key=cv2.contourArea)[:, 0]
    center = np.array([alpha.sum(axis=0) @ np.arange(alpha.shape[1]),
                       alpha.sum(axis=1) @ np.arange(alpha.shape[0])]) / alpha.sum()
    return main - center


def place_outline(outline, pose):
    return Polygon(outline @ rotation(pose[2]).T + pose[:2]).buffer(0)


def compare(outline, actual, expected):
    offset = float(np.linalg.norm(actual[:2] - expected[:2]))
    angle = float(abs(math.degrees((actual[2] - expected[2] + math.pi) % math.tau - math.pi)))
    p1 = place_outline(outline, actual)
    p2 = place_outline(outline, expected)
    common = p1.intersection(p2).area
    iou = common / (p1.area + p2.area - common)
    return {'offset_px': offset, 'angle_deg': angle, 'iou': iou,
            'accepted': offset <= 50 + 1e-9 and angle <= 10 + 1e-9 and iou >= .70 - 1e-12}


def score_geometry(public, reference, submitted):
    from render_plates import list_input_files

    inputs = list_input_files(public / 'inputs')
    layouts = get_submitted(submitted / 'placements.csv', inputs)
    details = []
    for joint in reference:
        plate, anchor_id, neighbor_id = joint['plate'], joint['a'], joint['b']
        result = {key: joint[key] for key in ('plate', 'a', 'b', 'source_pair')}
        anchor, neighbor = layouts.get((plate, anchor_id)), layouts.get((plate, neighbor_id))
        if anchor is None or neighbor is None:
            details.append({**result, 'accepted': False, 'reason': 'Missing valid placement'})
            continue
        actual = np.r_[rotation(anchor[2]).T @ (neighbor[:2] - anchor[:2]), neighbor[2] - anchor[2]]
        if not np.all(np.isfinite(actual)) or np.max(np.abs(actual[:2])) > 10000:
            details.append({**result, 'accepted': False, 'reason': 'Relative placement cannot meet the translation tolerance'})
            continue
        outline = load_outline(inputs[plate][neighbor_id])
        comparisons = {key: compare(outline, actual, np.array(joint[key]))
                       for key in ('released_pose', 'coherent_pose')}
        accepted = any(values['accepted'] for values in comparisons.values())
        details.append({**result, 'accepted': accepted, 'comparison': comparisons})
    return inputs, layouts, details


def candidate_error(error):
    if isinstance(error, OSError) and error.errno not in (None, errno.ENOENT, errno.EISDIR):
        raise error


def read_stack(path, labels, rgb):
    try:
        with tifffile.TiffFile(path) as tif:
            stored_labels = (tif.imagej_metadata or {}).get('Labels')
            if len(tif.pages) != len(labels) or (stored_labels is not None and stored_labels != labels):
                return None
            pixels = tif.asarray()
    except (OSError, ValueError, tifffile.TiffFileError) as error:
        candidate_error(error)
        return None
    if pixels.dtype != np.uint8 or pixels.shape[0] != len(labels):
        return None
    if rgb and pixels.ndim == 4 and pixels.shape[-1] == 3:
        return pixels
    if not rgb and pixels.ndim == 3:
        return pixels
    return None


def occupied_edges(mask):
    """The extreme indices of a plane or a stack, ignoring blank margins."""
    if mask.ndim == 3:
        mask = np.any(mask, axis=0)
    rows = np.flatnonzero(np.any(mask, axis=1))
    cols = np.flatnonzero(np.any(mask, axis=0))
    if len(rows) == 0:
        return None
    return int(rows[0]), int(cols[0]), int(rows[-1]), int(cols[-1])


def offsets_for(expected, observed):
    left = occupied_edges(expected)
    right = occupied_edges(observed)
    if left is None or right is None:
        return set()
    delta = [observed - expected for observed, expected in zip(right, left)]
    return {(vertical, horizontal) for vertical in (delta[0], delta[2]) for horizontal in (delta[1], delta[3])}


def overlap(expected_shape, observed_shape, offset):
    """Map the overlapping subrectangles without copying or expanding either canvas."""
    start = [max(0, -amount) for amount in offset]
    end = [min(expected, observed - delta) for expected, observed, delta in zip(expected_shape, observed_shape, offset)]
    if any(first >= last for first, last in zip(start, end)):
        return None
    source = tuple(slice(first, last) for first, last in zip(start, end))
    target = tuple(slice(first+delta, last+delta) for first, last, delta in zip(start, end, offset))
    return source, target


def compare_planes(expected, observed, expected_support, observed_support, alignment):
    region = overlap(expected_support.shape[-2:], observed_support.shape[-2:], alignment)
    if region is None:
        return False
    source, target = region
    for goal, actual, want, have in zip(expected, observed, expected_support, observed_support):
        support_wanted = want[source]
        support_found = have[target]
        if (support_wanted.sum() != want.sum() or support_found.sum() != have.sum()):
            return False
        active = support_wanted | support_found
        if not active.any():
            return False
        equal = goal[source] == actual[target]
        if equal.ndim == 3:
            equal = np.all(equal, axis=-1)
        if float(equal[active].mean()) < .995:
            return False
    return True


def compare_canvas(layers, preview, rgb, alpha, composite):
    expected_rgb = layers[..., :3]
    expected_alpha = layers[..., 3]
    expected_preview = np.asarray(preview)[None, ...]
    want_alpha = expected_alpha != 0
    want_rgb = np.any(expected_rgb != 0, axis=-1)
    want_preview = expected_preview[..., 3] != 0
    observed = {'rgb': rgb, 'alpha': alpha, 'preview': composite}
    have = {'rgb': None if rgb is None else np.any(rgb != 0, axis=-1),
            'alpha': None if alpha is None else alpha != 0,
            'preview': None if composite is None else composite[..., 3] != 0}
    expected_masks = {'rgb': want_rgb, 'alpha': want_alpha, 'preview': want_preview}
    candidates = set()
    for key, mask in have.items():
        if mask is not None:
            candidates.update((mask.shape[-2:], offset) for offset in offsets_for(expected_masks[key], mask))
    best = {'rgb': False, 'alpha': False, 'preview': False}
    best_alignment = None
    for shape, offset in sorted(candidates):
        same_shape = {key: mask is not None and mask.shape[-2:] == shape for key, mask in have.items()}
        present = {'rgb': False, 'alpha': False, 'preview': False}
        if same_shape['alpha']:
            present['alpha'] = compare_planes(expected_alpha, alpha, want_alpha, have['alpha'], offset)
        if same_shape['preview']:
            present['preview'] = compare_planes(expected_preview, composite, want_preview, have['preview'], offset)
        if same_shape['rgb']:
            rgb_support = have['alpha'] if present['alpha'] else have['rgb']
            present['rgb'] = compare_planes(expected_rgb, rgb, want_alpha, rgb_support, offset)
        if sum(present.values()) > sum(best.values()):
            best = present
            best_alignment = {'height': shape[0], 'width': shape[1], 'dx': offset[1], 'dy': offset[0]}
            if all(best.values()):
                break
    return {**best, 'shared_canvas_alignment': best_alignment}


def score_native(inputs, layouts, submitted):
    from rendering import plate_layers

    report = []
    for plate, paths in inputs.items():
        status = {'plate': plate, 'rgb': False, 'alpha': False, 'preview': False}
        if not all((plate, sherd) in layouts for sherd in paths):
            report.append(status)
            continue
        poses = {sh: np.r_[layouts[plate, sh][:2], math.degrees(layouts[plate, sh][2])] for sh in paths}
        rgb = read_stack(submitted / f'{plate}_rgb.tif', list(paths), rgb=True)
        alpha = read_stack(submitted / f'{plate}_alpha.tif', list(paths), rgb=False)
        composite = None
        try:
            with Image.open(submitted / f'{plate}_preview.png') as result:
                if result.format == 'PNG':
                    composite = np.asarray(result.convert('RGBA'))[None, ...]
        except (OSError, ValueError) as error:
            candidate_error(error)
        arrays = [array for array in (rgb, alpha, composite) if array is not None]
        if not arrays:
            report.append(status)
            continue
        max_span = max(max(array.shape[1:3]) for array in arrays)
        source_span = 0
        for path in paths.values():
            with Image.open(path) as source:
                source_span = max(source_span, sum(source.size))
        centers = np.array([pose[:2] for pose in poses.values()])
        if np.max(np.ptp(centers, axis=0)) > max_span + 2 * source_span:
            report.append({**status, 'reason': 'Exported canvases cannot contain the CSV layout'})
            continue
        layers, preview = plate_layers(paths, poses)
        report.append({'plate': plate, **compare_canvas(layers, preview, rgb, alpha, composite)})
    return report


