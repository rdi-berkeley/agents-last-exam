"""Source-ink evidence for equivalent text-box margins, not new annotations."""

import hashlib
import math
from pathlib import Path

from PIL import Image


SOURCE_SHA256 = "035a6b8de5a528ead36b8f3734730eb1a4930537754a8cf4c63265dbf67a7a9e"


def load_source_image(path, size):
    path = Path(path)
    if hashlib.sha256(path.read_bytes()).hexdigest() != SOURCE_SHA256:
        raise RuntimeError("Canonical source image changed")
    with Image.open(path) as image:
        if image.size != size:
            raise RuntimeError("Canonical source image dimensions changed")
        return image.convert("L")


def reading_dimensions(box, rotation):
    width, height = box[2] - box[0], box[3] - box[1]
    return (height, width) if rotation in ("cw", "ccw") else (width, height)


def margin_candidate(box, reference_box, rotation):
    width, height = reading_dimensions(box, rotation)
    reference_width, reference_height = reading_dimensions(reference_box, rotation)
    if min(width, height, reference_width, reference_height) <= 0:
        return False
    padding = 0.5 * reference_height
    return (width <= reference_width + reference_height
            and height <= 2 * reference_height
            and box[0] >= reference_box[0] - padding
            and box[1] >= reference_box[1] - padding
            and box[2] <= reference_box[2] + padding
            and box[3] <= reference_box[3] + padding)


def ink_components(image, box, rotation):
    left, top = max(0, math.floor(box[0])), max(0, math.floor(box[1]))
    right, bottom = min(image.width, math.ceil(box[2])), min(image.height, math.ceil(box[3]))
    reference_width, reference_height = reading_dimensions(box, rotation)
    padding = math.ceil(0.5 * reference_height)
    perpendicular = 0 if rotation in ("cw", "ccw") else 1
    pixels = image.load()
    remaining = {(column, row)
                 for row in range(max(0, top - padding), min(image.height, bottom + padding))
                 for column in range(max(0, left - padding), min(image.width, right + padding))
                 if pixels[column, row] < 128}
    components, component_bounds = [], []
    while remaining:
        pending = [remaining.pop()]
        component = []
        while pending:
            column, row = pending.pop()
            component.append((column, row))
            for offset_column, offset_row in ((-1, -1), (0, -1), (1, -1), (-1, 0),
                                              (1, 0), (-1, 1), (0, 1), (1, 1)):
                neighbor = (column + offset_column, row + offset_row)
                if neighbor in remaining:
                    remaining.remove(neighbor)
                    pending.append(neighbor)
        visible = [(column, row) for column, row in component
                   if left <= column < right and top <= row < bottom]
        if len(visible) < 2:
            continue
        bounds = [min(point[0] for point in visible), min(point[1] for point in visible),
                  max(point[0] for point in visible) + 1, max(point[1] for point in visible) + 1]
        full_height = (max(point[perpendicular] for point in component)
                       - min(point[perpendicular] for point in component) + 1)
        visible_height = bounds[perpendicular + 2] - bounds[perpendicular]
        crop_bounds = (left, top, right, bottom)
        touches_edge = (bounds[perpendicular] == crop_bounds[perpendicular]
                        or bounds[perpendicular + 2] == crop_bounds[perpendicular + 2])
        if (touches_edge and visible_height <= 0.25 * reference_height
                and full_height >= 0.5 * reference_height and len(component) >= 5 * len(visible)):
            continue
        components.append(visible)
        component_bounds.append(bounds)
    excluded = set()
    parallel = 1 - perpendicular
    edge_bands = ([], [])
    for index, bounds in enumerate(component_bounds):
        width, height = reading_dimensions(bounds, rotation)
        if height > 0.25 * reference_height:
            continue
        if width >= 0.8 * reference_width:
            excluded.add(index)
        if bounds[perpendicular + 2] <= box[perpendicular] + 0.25 * reference_height:
            edge_bands[0].append(index)
        if bounds[perpendicular] >= box[perpendicular + 2] - 0.25 * reference_height:
            edge_bands[1].append(index)
    for band in edge_bands:
        occupied = {position for index in band
                    for position in range(component_bounds[index][parallel], component_bounds[index][parallel + 2])}
        if len(occupied) >= 0.8 * reference_width:
            excluded.update(band)
    return [component for index, component in enumerate(components) if index not in excluded]


def cached_ink_components(image, box, rotation, cache):
    key = (*box, rotation)
    if key not in cache:
        cache[key] = ink_components(image, box, rotation)
    return cache[key]


def contains_pixel(box, column, row):
    return box[0] <= column + 0.5 < box[2] and box[1] <= row + 0.5 < box[3]


def text_margin_match(box, option, image, cache, reference_texts, components=None):
    if not margin_candidate(box, option["bbox"], option["rot"]):
        return None
    if components is None:
        components = cached_ink_components(image, option["bbox"], option["rot"], cache)
    if not components:
        return None
    covered = [sum(contains_pixel(box, column, row)
                   for column, row in component) for component in components]
    count = sum(map(len, components))
    coverage = sum(covered) / count
    minimum_component_coverage = min(amount / len(component)
                                     for amount, component in zip(covered, components))
    if coverage < 0.98 or minimum_component_coverage < 0.9:
        return None
    neighboring_ink = 0
    for index, neighbor in enumerate(reference_texts):
        neighbor_box = neighbor["bbox"]
        if (index in option["indices"]
                or min(box[2], neighbor_box[2]) <= max(box[0], neighbor_box[0])
                or min(box[3], neighbor_box[3]) <= max(box[1], neighbor_box[1])):
            continue
        neighbor_components = cached_ink_components(image, neighbor_box, neighbor["rot"], cache)
        added = [sum(contains_pixel(box, column, row)
                     and not contains_pixel(option["bbox"], column, row)
                     for column, row in component) for component in neighbor_components]
        added_count = sum(added)
        neighboring_ink += added_count
        if added_count >= 2 and (added_count >= 0.1 * sum(map(len, neighbor_components))
                                 or any(amount >= 0.5 * len(component)
                                        for amount, component in zip(added, neighbor_components))):
            return None
    return {"method": "source_ink_margin_equivalence", "ink_coverage": coverage,
            "minimum_component_coverage": minimum_component_coverage,
            "ink_pixels": count, "components": len(components),
            "neighboring_text_ink_pixels": neighboring_ink}
