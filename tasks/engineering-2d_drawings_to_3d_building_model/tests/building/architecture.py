"""Measure physical geometry independently of object labels. Lengths here are metres."""

import numpy as np
from PIL import Image, ImageDraw

from north_facade import _north_depth


FOOTPRINT = np.array([
    (52.831, 2.9), (58.022, 43.100020), (58.022, 47.400022),
    (31.178, 67.9376), (0.013, 67.8499), (1.838, 34.8708),
    (4.586, 23.1898), (10.227, 2.9), (15.041, 0), (26.041, 0),
])
CELL = 0.125
MEZZANINES = (4.03, 6.13, 7.83)


def sections(triangles, height):
    """Intersect triangles with a horizontal plane, taking shared endpoints half-open."""
    above = triangles[:, :, 2] > height
    crossing = above != np.roll(above, 1, axis=1)
    start = triangles[crossing]
    delta = np.roll(triangles, 1, axis=1)[crossing] - start
    fraction = (height - start[:, 2]) / delta[:, 2]
    return (start[:, :2] + fraction[:, None] * delta[:, :2]).reshape(-1, 2, 2)


def raster(shapes, origin, size):
    image = Image.new('L', tuple(size))
    draw = ImageDraw.Draw(image)
    for shape in np.rint((shapes[:, :, :2] - origin) / CELL).astype(int):
        coords = shape.flatten().tolist()
        if len(shape) == 2:
            draw.line(coords, fill=1)
        else:
            draw.polygon(coords, fill=1)
    return image


def wall_points(segments):
    """Keep continuous ground-storey runs, not isolated runway posts or piers."""
    if not segments.size:
        return np.empty((0, 2))
    origin = segments.min(axis=(0, 1))
    cells = set()
    for start, end in (segments - origin) / CELL:
        count = int(np.ceil(np.max(abs(end - start)))) + 1
        cells.update(map(tuple, np.rint(np.linspace(start, end, count)).astype(int).tolist()))
    runs = []
    while cells:
        component = [cells.pop()]
        for col, row in component:
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    neighbor = col + dx, row + dy
                    if neighbor in cells:
                        cells.remove(neighbor)
                        component.append(neighbor)
        if np.ptp(component, axis=0).max() * CELL >= 2.5:
            runs.extend(component)
    return np.array(runs).reshape(-1, 2) * CELL + origin


def ground_datum(triangles):
    """Accept an extensive floor surface or the bases of storey walls at grade."""
    heights = triangles[:, :, 2]
    flat = triangles[(abs(heights).max(axis=1) <= 0.45) & (np.ptp(heights, axis=1) <= 0.05)]
    area = abs(np.cross(flat[:, 1] - flat[:, 0], flat[:, 2] - flat[:, 0])[:, 2]).sum() / 2
    edges = np.roll(triangles, 1, axis=1)
    bases = (abs(heights) <= 0.45) & (abs(edges[:, :, 2] - heights) <= 0.05)
    bases &= heights.max(axis=1)[:, None] > heights + 0.01
    runs = wall_points(np.stack((triangles[bases, :2], edges[bases, :2]), axis=1))
    walls = wall_points(sections(triangles, 0.5))
    upper = wall_points(sections(triangles, 3.2))
    continuity = len(walls) / max(1, len(upper))
    return {"grade_face_area_m2": round(float(area), 1), "base_run_cells": len(runs),
            "storey_wall_cells": len(walls), "wall_ratio": round(continuity, 3),
            "passed": bool(continuity >= 0.55 and len(walls) * CELL >= 10 and
                           (len(runs) * CELL >= 10 or area >= 40))}


def wall_layout(walls, tower_low, tower_high):
    """Register the southern datum and median of independent western/southern landmarks."""
    if not len(walls):
        return np.zeros(2), {"passed": False, "reason": "no ground-storey wall runs"}
    tower = ((walls >= tower_low - 0.4) & (walls <= tower_high + 0.4)).all(axis=1)
    hall = walls[~tower] if not tower.all() else walls
    south = hall[:, 1].min()
    west_module = hall[(hall[:, 1] > south + 22) & (hall[:, 1] < south + 39)]
    pavilion = hall[hall[:, 1] > south + 44]
    frontage = hall[hall[:, 1] < south + 1.8, 0]
    shifts = []
    if len(pavilion):
        shifts.append(pavilion[:, 0].min() - FOOTPRINT[4, 0])
    if len(west_module):
        shifts.append(west_module[:, 0].min() - FOOTPRINT[5, 0])
    if 7 <= np.ptp(frontage) <= 15:
        shifts.append((frontage.min() + frontage.max()) / 2 - FOOTPRINT[8:10, 0].mean())
    west = np.median(shifts) if shifts else hall[:, 0].min() - FOOTPRINT[:, 0].min()
    origin = np.array([west, south])
    walls = walls - origin
    edges = np.roll(FOOTPRINT, -1, axis=0) - FOOTPRINT
    outward = edges[:, ::-1] * [1, -1] / np.linalg.norm(edges, axis=1)[:, None]
    excess = ((walls @ outward.T) - (FOOTPRINT * outward).sum(axis=1)).max(axis=1)
    north = walls[~tower & (walls[:, 1] > 62) & (walls[:, 0] < 34)]
    north_width = np.ptp(north[:, 0]) if len(north) else 0
    hall_excess = float(excess[~tower].max(initial=0))
    tower_excess = float(excess[tower].max(initial=0))
    return origin, {"translation_m": origin.round(3).tolist(),
                    "wall_spans_m": np.ptp(walls, axis=0).round(2).tolist(),
                    "max_wall_excess_m": round(max(hall_excess, tower_excess), 2),
                    "hall_excess_m": round(hall_excess, 2), "tower_excess_m": round(tower_excess, 2),
                    "north_pavilion_width_m": round(float(north_width), 2),
                    "passed": bool(north_width >= 12 and hall_excess <= 2)}


def circulation(triangles, low, high):
    """Look behind the shell at multiple storeys for a shaft or ascending flights."""
    size = np.ceil((high - low) / CELL).astype(int) + 1
    if size.min() < 8 or size.max() > 320:
        return {"passed": False, "reason": "no narrow upper Tower"}
    cuts = [np.asarray(raster(sections(triangles, height), low, size), dtype=bool)
            for height in (18.5, 22.5, 26.5, 30.5)]
    persistent = np.sum(cuts, axis=0) >= 3
    interior = np.ones_like(persistent)
    for axis in (0, 1):
        for reverse in (False, True):
            section = np.flip(persistent, axis) if reverse else persistent
            inside = np.maximum.accumulate(section, axis=axis)
            inside = np.roll(inside, 6, axis=axis)
            np.swapaxes(inside, axis, 0)[:6] = False
            interior &= np.flip(inside, axis) if reverse else inside
    shaft = persistent & interior
    spans = [int(shaft.any(axis=axis).sum()) * CELL for axis in (0, 1)]

    centers = triangles.mean(axis=1)
    upper = (centers[:, 2] > 17) & (centers[:, 2] < 32)
    upper &= ((centers[:, :2] > low + 0.3) & (centers[:, :2] < high - 0.3)).all(axis=1)
    flights = triangles[upper]
    projected = abs(np.cross(flights[:, 1] - flights[:, 0], flights[:, 2] - flights[:, 0])[:, 2]) / 2
    steps = np.zeros(30)
    for heights, area in zip(flights[projected > 0, :, 2], projected[projected > 0]):
        start, end = np.clip(((np.array([heights.min(), heights.max()]) - 17) * 2).astype(int), 0, 29)
        steps[start:end + 1] += area / (end - start + 1)
    active = int((steps >= 0.3).sum())
    return {"interior_wall_spans_m": spans, "occupied_half_meter_bins": active,
            "passed": bool(min(spans) >= 1.25 or active >= 18)}


def tower_bounds(triangles):
    """Estimate the typical storey footprint without cap, parapet or local projections."""
    bounds = []
    for level in (25.5, 27.5, 30.5):
        cut = sections(triangles, level).reshape(-1, 2)
        if len(cut):
            bounds.append([cut.min(axis=0), cut.max(axis=0)])
    return np.median(bounds, axis=0) if bounds else np.zeros((2, 2))


def main_plate_spans(roof):
    """Measure sustained roof coverage. Short lateral annexes do not define hall edges."""
    spans = []
    for axis in (0, 1):
        coverage = roof.sum(axis=axis)
        occupied = coverage[coverage > 0]
        if not occupied.size:
            return [0, 0]
        # Compare each strip with typical long strips on the same axis. Using the
        # upper quartile avoids a single deep projection defining the cutoff.
        core = np.flatnonzero(coverage >= np.quantile(occupied, 0.75) / 3)
        # Restore the same one metre removed by the 9-cell erosion.
        spans.append(round(float(np.ptp(core) + 8) * CELL, 2))
    return spans


def hall_plates(triangles, tower_low, tower_high):
    """Measure union areas, eroding narrow strips to exclude beams and wall caps."""
    normal = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    flat = triangles[abs(normal[:, 2]) > 0.97 * np.linalg.norm(normal, axis=1)]
    heights = flat[:, :, 2].mean(axis=1)
    origin = np.array([-12, -12])
    size = (720, 800)
    grid_x, grid_y = np.meshgrid(*(origin[axis] + CELL * np.arange(size[axis]) for axis in (0, 1)))
    tower = ((grid_x >= tower_low[0]) & (grid_x <= tower_high[0]) &
             (grid_y >= tower_low[1]) & (grid_y <= tower_high[1]))

    def broad_plate(selected):
        cells = np.asarray(raster(flat[selected], origin, size), dtype=bool)
        for axis in (0, 1):
            cells = np.lib.stride_tricks.sliding_window_view(cells, 9, axis=axis).all(axis=-1)
        return np.pad(cells, 4) & ~tower

    roof = broad_plate(abs(heights - 11.82) <= 1.25)
    roof_size = main_plate_spans(roof)
    modules = broad_plate((heights > 13) & (heights < 20))
    hall = roof | modules
    areas = []
    elevations = []
    for level in MEZZANINES:
        candidates = abs(heights - level) <= 0.6
        best_area, best_height = 0, None
        for height in np.unique(heights[candidates].round(1)):
            plate = broad_plate(candidates & (abs(heights - height) <= 0.13)) & hall
            area = round(float(plate.sum()) * CELL**2, 2)
            if area and (area > best_area or (area == best_area and abs(height - level) < abs(best_height - level))):
                best_area, best_height = area, float(height)
        areas.append(best_area)
        elevations.append(best_height)
    return roof_size, {"target_levels_m": list(MEZZANINES), "inner_plate_areas_m2": areas,
                       "min_inner_area_m2": min(areas),
                       "measured_levels_m": elevations,
                       "passed": all(12 <= area <= 1350 for area in areas) and
                       bool(np.diff(elevations).min() >= 1)}


def architecture(vertices, faces):
    triangles = vertices[faces] / 1000
    walls = wall_points(np.concatenate([sections(triangles, level) for level in (0.75, 1.5, 2.4)]))
    low, high = tower_bounds(triangles)
    origin, layout = wall_layout(walls, low, high)
    triangles[:, :, :2] -= origin
    low, high = low - origin, high - origin
    core = circulation(triangles, low, high)
    roof, mezz = hall_plates(triangles, low, high)
    width, depth = high - low
    top = triangles[:, :, 2].max()
    dimensions = {"hall_roof_spans_m": roof, "tower_with_annex_m": (high - low).round(2).tolist(),
                  "tower_top_m": round(float(top), 2),
                  "passed": bool(33 <= roof[0] <= 45 and 51 <= roof[1] <= 65 and
                                 15 <= width <= 23 and 7 <= depth <= 12 and 34 <= top <= 47)}
    elevated = triangles[(triangles[:, :, 2] >= 2.5) & (triangles[:, :, 2] <= 14)]
    reach = elevated[:, 0].max(initial=0) - FOOTPRINT[:, 0].max()
    return {"layout": layout, "dimensions": dimensions, "mezzanines": mezz, "core": core,
            "east_projection_m": round(float(max(0, reach)), 2)}


def geometry_vetoes(measured, tower):
    vetoes = {}
    if not measured['dimensions']['passed']:
        vetoes[1] = 'Hall ceiling or Hall/Tower dimensions materially off scale'
    missing = [name for name, check in [('upper Tower slabs', tower), ('Hall mezzanines', measured['mezzanines']),
                                         ('Tower circulation core', measured['core'])] if not check['passed']]
    if missing:
        vetoes[2] = 'Insufficient geometry: ' + ', '.join(missing)
    if measured['layout'].get('tower_excess_m', 0) > 2:
        vetoes[3] = 'Tower ground-storey walls materially outside the positioning outline'
    if not measured['layout']['passed']:
        vetoes[7] = 'Missing northern Foodcourt or walls materially outside the positioning outline'
    if measured['east_projection_m'] < 3:
        vetoes[8] = 'No appreciable elevated projection east of the footprint'
    return vetoes


def south_depth(vertices, faces, origin):
    """Colour the nearest visible surface in the Hall bays, not hidden edges."""
    local = vertices - np.array([*origin, 0]) * 1000
    local[:, 1] *= -1
    cols, _, depth = _north_depth(local, faces, 13_000)
    distance = -depth[(cols >= 0) & (cols <= 47_000)].T[::-1]
    if not distance.size:
        return Image.new('RGB', (1, 1), 'white')
    pixels = np.full((*distance.shape, 3), 255, dtype=np.uint8)
    pixels[np.isfinite(distance)] = (91, 193, 224)
    pixels[distance <= 6000] = (44, 49, 57)
    return Image.fromarray(pixels).resize((distance.shape[1]*5, distance.shape[0]*5), Image.Resampling.NEAREST)


def tower_sections(vertices, faces):
    """Local cuts through the Tower and annex; the surrounding building is cropped out."""
    triangles = vertices[faces] / 1000
    sheet = Image.new('RGB', (960, 800), 'white')
    (west, south), (east, north) = tower_bounds(triangles)
    if east <= west or north <= south:
        return sheet

    def panel(rect, lines, lower, upper_bound, label):
        image = Image.new('RGB', (rect[2], rect[3] - 25), 'white')
        scale = min((np.array(image.size) - 10) / np.maximum(np.subtract(upper_bound, lower), 1))
        draw = ImageDraw.Draw(image)
        for line in lines:
            pixels = (line - lower) * [scale, -scale] + [5, image.height - 5]
            draw.line(pixels.flatten().tolist(), fill='black', width=2)
        sheet.paste(image, (rect[0], rect[1] + 25))
        ImageDraw.Draw(sheet).text(rect[:2], label, fill='black', font_size=16)

    for index, height in enumerate((18.5, 26.5)):
        panel((index * 480, 0, 480, 240), sections(triangles, height), (west, south), (east, north),
              f'Plan at {height} m (north up)')
    for index, fraction in enumerate((0.3, 0.5, 0.7)):
        lines = sections(triangles[:, :, [0, 2, 1]], south + (north - south) * fraction)
        panel((index * 320, 240, 320, 560), lines, (west, 0), (east, triangles[:, :, 2].max()),
              f'West to east, {fraction:.0%} from south')
    return sheet
