import json
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage


MAX_SLICES = 48
MAX_COMPONENTS = 24
PANEL_SIZE = 256
ROWS_PER_SHEET = 6


def component_summary(mask, suv, affine):
    components, count = ndimage.label(mask, np.ones((3, 3, 3)))
    counts = np.bincount(components.ravel())
    selected = sorted(range(1, count + 1), key=lambda code: (-int(counts[code]), code))[:MAX_COMPONENTS]
    boxes = ndimage.find_objects(components)
    records = []
    for code in selected:
        box = boxes[code - 1]
        local = components[box] == code
        indices = np.argwhere(local) + np.array([part.start for part in box])
        centroid = affine[:3, :3] @ indices.mean(axis=0) + affine[:3, 3]
        records.append({'component': code, 'voxels': int(counts[code]),
                        'ijk_box_exclusive': [[part.start, part.stop] for part in box],
                        'centroid_ras_mm': centroid.tolist(),
                        'suvmax': float(suv[box][local].max())})
    return {'count': count, 'largest_components': records,
            'omitted_components': count - len(records),
            'omitted_voxels': int(mask.sum()) - sum(record['voxels'] for record in records)}


def select_slices(candidate, reference):
    occupied = np.flatnonzero(np.any(candidate | reference, axis=(0, 1)))
    wanted = sorted({int(np.clip(index + delta, 0, candidate.shape[2] - 1))
                     for index in occupied for delta in (-1, 0, 1)})
    if len(wanted) <= MAX_SLICES:
        return wanted, []
    changes = np.count_nonzero(candidate != reference, axis=(0, 1))
    selected = {wanted[0], wanted[-1]}
    selected.update(wanted[int(index)] for index in np.linspace(0, len(wanted) - 1, MAX_SLICES // 2))
    selected.update(sorted(wanted, key=lambda index: (-int(changes[index]), index))[:MAX_SLICES // 4])
    for index in wanted:
        if len(selected) == MAX_SLICES:
            break
        selected.add(index)
    return sorted(selected), sorted(set(wanted) - selected)


def rgb_views(suv, hu, candidate, reference):
    gray = np.clip((hu + 160) / 400, 0, 1)
    intensity = np.clip(suv / 8, 0, 1)
    ct = np.repeat(gray[..., None], 3, axis=2)
    pet = np.repeat((1 - intensity)[..., None], 3, axis=2)
    fusion = ct * (1 - .5 * intensity[..., None])
    fusion[..., 0] += .5 * intensity
    fusion[..., 1] += .2 * intensity
    outlined = []
    for mask in (candidate, reference):
        edge = mask & ~ndimage.binary_erosion(mask)
        view = fusion.copy()
        view[edge] = (0, 1, 1)
        outlined.append(view)
    return (ct, pet, *outlined)


def panel(data, size):
    image = Image.fromarray(np.uint8(np.clip(data, 0, 1) * 255))
    scale = size / max(image.size)
    image = image.resize((max(1, round(image.width * scale)), max(1, round(image.height * scale))),
                         Image.Resampling.NEAREST)
    canvas = Image.new('RGB', (size, size), '#222222')
    canvas.paste(image, ((size - image.width) // 2, (size - image.height) // 2))
    return canvas


def render_evidence(labels, truth, suv, hu, affine, code, directory):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    candidate = labels == code
    reference = truth == code
    union = candidate | reference
    selected, omitted = select_slices(candidate, reference)
    coordinates = np.argwhere(np.any(union, axis=2))
    if not len(coordinates):
        raise ValueError('Contour review requires nonempty source or candidate support')
    lower = np.maximum(coordinates.min(axis=0) - 18, 0)
    upper = np.minimum(coordinates.max(axis=0) + 19, candidate.shape[:2])
    box = tuple(slice(int(start), int(stop)) for start, stop in zip(lower, upper))
    counts = {'candidate': np.count_nonzero(candidate, axis=(0, 1)),
              'anchor': np.count_nonzero(reference, axis=(0, 1)),
              'different': np.count_nonzero(candidate != reference, axis=(0, 1))}
    details = {
        'compartment': ('superior', 'inferior')[code - 1],
        'panel_key': 'CT, PET, A=candidate on fusion, B=immutable publisher contour on fusion; cyan edges',
        'windows': {'ct_hu': [-160, 240], 'pet_suvbw': [0, 8]},
        'affine_ras_mm': affine.tolist(),
        'native_axial_xy_box_exclusive': [[part.start, part.stop] for part in box],
        'selected_native_k': selected,
        'omitted_native_k': omitted,
        'selection': 'All support slices plus adjacent slices when <=48; otherwise uniform, largest disagreement, then ascending support; no recursive splitting.',
        'per_native_slice': [{'k': index, **{name: int(values[index]) for name, values in counts.items()}}
                             for index in range(labels.shape[2]) if any(values[index] for values in counts.values())],
        'A': component_summary(candidate, suv, affine),
        'B': component_summary(reference, suv, affine),
    }
    metadata = directory / 'contours.json'
    metadata.write_text(json.dumps(details, indent=2), encoding='utf-8')
    files = [str(metadata.resolve())]
    for start in range(0, len(selected), ROWS_PER_SHEET):
        slices = selected[start:start + ROWS_PER_SHEET]
        sheet = Image.new('RGB', (PANEL_SIZE * 4, (PANEL_SIZE + 22) * len(slices)), '#222222')
        draw = ImageDraw.Draw(sheet)
        for row, index in enumerate(slices):
            view_box = box + (index,)
            views = rgb_views(suv[view_box].T, hu[view_box].T,
                              candidate[view_box].T, reference[view_box].T)
            for column, data in enumerate(views):
                position = (column * PANEL_SIZE, row * (PANEL_SIZE + 22))
                draw.text((position[0] + 4, position[1] + 4),
                          f'K={index} ' + ('CT', 'PET 0-8', 'A', 'B')[column], fill='white')
                sheet.paste(panel(data, PANEL_SIZE), (position[0], position[1] + 22))
        filename = directory / f'axial-{start // ROWS_PER_SHEET:02d}.png'
        sheet.save(filename)
        files.append(str(filename.resolve()))
    context = Image.new('RGB', (PANEL_SIZE * 4, (PANEL_SIZE + 22) * 4), '#222222')
    draw = ImageDraw.Draw(context)
    center = np.rint(np.argwhere(union).mean(axis=0)).astype(int)
    for row, (axis, index) in enumerate(((2, center[2]), (1, center[1]),
                                        (0, center[0]), (1, max(0, center[1] - 8)))):
        view_box = [slice(None)] * 3
        view_box[axis] = index
        view_box = tuple(view_box)
        views = rgb_views(suv[view_box].T, hu[view_box].T,
                          candidate[view_box].T, reference[view_box].T)
        for column, data in enumerate(views):
            position = (column * PANEL_SIZE, row * (PANEL_SIZE + 22))
            draw.text((position[0] + 4, position[1] + 4),
                      f'axis={axis}, index={index} ' + ('CT', 'PET', 'A', 'B')[column], fill='white')
            context.paste(panel(data, PANEL_SIZE), (position[0], position[1] + 22))
    filename = directory / 'context.png'
    context.save(filename)
    files.append(str(filename.resolve()))
    return files


def review_prompt(metric):
    common = (
        'Review the supplied study PET/CT contour, NOT patient diagnosis. A is the submitted '
        'contour and B is an immutable publisher annotation used as a numerical anchor. Neither '
        'is automatically anatomically correct. Do not penalize a supported A merely for differing '
        'from B, and do not assume unannotated uptake is physiological. Use CT localization and '
        'PET continuity, including adjacent empty slices and the unoutlined CT/PET panels. '
        'Do not use voxel-count similarity as evidence of anatomical validity. Explain concrete '
        'image locations, native K indices and anatomic support for your verdict. Review the '
        'delivered image content, not software, method prose, reports or solver history. '
        'The metadata discloses deterministic selection and any omitted slices/components. '
        'Judge the supplied images with the full slice-count profile and context views; omission '
        'from the contact sheet is not itself a candidate defect. '
    )
    if metric == 'dice':
        return common + (
            'Decide target identity/volumetric localization ONLY: does A delineate the supported '
            'discrete target foci without a material missing focus or physiological, vascular, '
            'urinary or artifact inclusion? A must represent meaningful tumour volumes, not '
            'isolated points, tiny cores, or another superficial localization proxy. Minor '
            'boundary interpretation is permitted. '
            'Do not award support if diffuse uptake or unrelated structures replace targets. '
            'Do not assess boundary coverage, exact edge placement, or quantitative agreement; '
            'those have independent criteria. Choose image_supported only when paired-image '
            'evidence affirmatively supports this interpretation; otherwise retain the anchor score.'
        )
    return common + (
        'Decide 3D boundary support ONLY: do the selected foci in A follow the image-supported '
        'extent through adjacent native slices, with reasonable partial-volume edge choices and '
        'without material cut-off, holes, bridging, or extension into neighbouring non-target '
        'anatomy? Inspect superior/inferior endings, not just peak slices. Do not grade a wholly '
        'missing focus or target identity here; those belong to the localization criterion. '
        'Do not grade metabolic measurements. Choose image_supported only with affirmative '
        'paired-image support; otherwise retain the anchor score.'
    )


def review_overlap(verification, prefix, scores, files, weights):
    result = {}
    for metric in ('dice', 'coverage'):
        name = prefix + '_' + metric
        anchor = scores[name]
        if anchor == 1:
            continue
        result[name] = verification.judge(
            'llm', name, weight=weights[name], prompt=review_prompt(metric), files=files,
            rubric={
                'anchor': {'score': anchor, 'description': 'No affirmative basis to override numerical anchor credit.'},
                'image_supported': {'score': 1.0, 'description': 'The independent image-content criterion is fully satisfied.'},
            })
    return result
