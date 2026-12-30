from pathlib import Path
import subprocess

import numpy as np
from scipy import ndimage

from access_core import AFFINE, CASE, COMPONENTS, REVISION, SEGMENTS, TASK_ID

FACE = ndimage.generate_binary_structure(3, 1)
FULL = ndimage.generate_binary_structure(3, 3)


def focus_components(labels):
    component_map, total = ndimage.label(labels == 3, FULL)
    boxes = ndimage.find_objects(component_map)
    rows = []
    for focus_id, box in enumerate(boxes, 1):
        local = component_map[box] == focus_id
        coordinates = np.argwhere(local) + np.array([part.start for part in box])
        extension = tuple(slice(max(0, part.start - 1), min(labels.shape[axis], part.stop + 1)) for axis, part in enumerate(box))
        contact = ndimage.binary_dilation(component_map[extension] == focus_id, FACE) & (labels[extension] == 2)
        count = len(coordinates)
        censored = any(part.start < 4 or part.stop > labels.shape[axis] - 4 for axis, part in enumerate(box))
        contacts = int(contact.sum())
        rows.append({
            'seed_contacts': contacts, 'focus_id': focus_id, 'voxel_count': count,
            'censored': bool(censored), 'eligible': bool(count >= 8 and not censored and contacts > 0),
            'centroid_zyx': coordinates.mean(axis=0).tolist(),
        })
    return component_map, rows


def breadth_first_access(lumen, seeds, directory, executable):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    lumen_path, seed_path, access_path = [directory / name for name in ('lumen.bin', 'seeds.bin', 'access.bin')]
    lumen.astype(np.uint8).tofile(lumen_path)
    seeds.astype(np.uint8).tofile(seed_path)
    subprocess.run([str(executable), *map(str, lumen.shape), str(lumen_path), str(seed_path), str(access_path)], check=True, timeout=240)
    result = np.fromfile(access_path, dtype=np.int32).reshape(lumen.shape).astype(np.float32)
    for path in (lumen_path, seed_path, access_path):
        path.unlink()
    return result


def summary(values, percentile=None):
    if not len(values):
        return None
    if percentile is not None:
        return float(np.percentile(values, percentile, method='linear'))
    return float(values.mean(dtype=np.float64))


def number(value):
    return '' if value is None else format(value, '.17g')


def derive(labels, gray, directory, executable):
    lumen = labels == 2
    focus_map, foci = focus_components(labels)
    eligible_ids = [row['focus_id'] for row in foci if row['eligible']]
    eligible_mask = np.isin(focus_map, eligible_ids)
    seeds = ndimage.binary_dilation(eligible_mask, FACE) & lumen
    access = breadth_first_access(lumen, seeds, directory, executable)
    reachable = access >= 0
    detour = np.full(labels.shape, np.nan, np.float32)
    lower = ndimage.distance_transform_cdt(~seeds, metric='taxicab') if seeds.any() else np.zeros(labels.shape, np.int32)
    nonseed = reachable & (lower > 0)
    detour[nonseed] = access[nonseed] / (2 * lower[nonseed])
    component_map, total = ndimage.label(lumen, FACE)
    component_rows = []
    for component_id, box in enumerate(ndimage.find_objects(component_map), 1):
        selected = component_map[box] == component_id
        count = int(selected.sum())
        if count < 125:
            continue
        distances = access[box][selected]
        distances = distances[distances >= 0]
        ratios = detour[box][selected]
        ratios = ratios[np.isfinite(ratios)]
        seed_count = int(seeds[box][selected].sum())
        extension = tuple(slice(max(0, part.start - 1), min(labels.shape[axis], part.stop + 1)) for axis, part in enumerate(box))
        neighbors = ndimage.binary_dilation(component_map[extension] == component_id, FACE) & eligible_mask[extension]
        focus_ids = np.unique(focus_map[extension][neighbors])
        touches = any(part.start == 0 or part.stop == labels.shape[axis] for axis, part in enumerate(box))
        component_rows.append([
            component_id, count, int(touches), seed_count,
            ';'.join(str(int(focus_id)) for focus_id in focus_ids if focus_id), int(bool(len(distances))),
            number(summary(distances)), number(summary(distances, 50)), number(summary(distances, 95)),
            number(float(distances.max()) if len(distances) else None), number(summary(ratios)), number(summary(ratios, 95)),
        ])
    measurements = []
    for label_id, name in enumerate(SEGMENTS, 1):
        selected = labels == label_id
        count = int(selected.sum())
        measurements.append([
            label_id, name, count, number(count * abs(float(np.linalg.det(AFFINE[:3, :3]))) / 1000),
            number(float(gray[selected].mean()) if count else None), int(ndimage.label(selected, FACE)[1]),
        ])
    distances = access[reachable]
    ratios = detour[nonseed]
    lumen_count = int(lumen.sum())
    reachable_count = len(distances)
    stats = {
        'focus_count': len(foci), 'eligible_focus_count': len(eligible_ids), 'seed_voxels': int(seeds.sum()),
        'lumen_components': int(total), 'reachable_voxels': reachable_count,
        'unreachable_voxels': lumen_count - reachable_count,
        'reachable_fraction': reachable_count / lumen_count if lumen_count else None,
        'mean_access_nm': summary(distances), 'p95_access_nm': summary(distances, 95),
        'max_access_nm': float(distances.max()) if len(distances) else None,
        'detour_sample_voxels': len(ratios), 'mean_lattice_detour': summary(ratios),
        'p95_lattice_detour': summary(ratios, 95), 'detour_over_1p20_voxels': int((ratios > np.float32(1.20)).sum()),
    }
    qc = {
        'schema_version': 1, 'task_id': TASK_ID, 'revision': REVISION, 'case': CASE,
        'shape_xyz': list(labels.shape[::-1]), 'ras_from_ijk_mm': AFFINE.tolist(), 'pitch_nm': 2.,
        'label_counts': {name: row[2] for name, row in zip(SEGMENTS, measurements)},
        'focus_diagnostics': foci, 'access_statistics': stats,
        'audited_lumen_components': len(component_rows), 'subthreshold_lumen_components': int(total) - len(component_rows),
        'distance_sentinels': {'outside_lumen': -2, 'unreachable_lumen': -1},
        'geometry_scope': 'Six-neighbor observed image window only; not biological transport or outside-window disconnection.',
    }
    return access, detour, measurements, component_rows, qc
