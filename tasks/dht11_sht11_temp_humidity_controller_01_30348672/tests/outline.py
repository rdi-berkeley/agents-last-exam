import math

from shapely.geometry import LineString, MultiPoint, Polygon
from shapely.ops import polygonize_full, unary_union

from geometry import arc_points, arc_sweep, pad_hole_geometry, path_geometry
from native import MIL


JOIN_TOLERANCE_MM = 0.02


def path_lines(path):
    if not path:
        return []
    if isinstance(path[0], list):
        return [line for child in path for line in path_lines(child)]
    if path[0] in ('R', 'CIRCLE'):
        shape = path_geometry(path, filled=True)
        return [list(shape.exterior.coords)]
    points = [(float(path[0]), float(path[1]))]
    index = 2
    while index < len(path):
        command = path[index]
        if command == 'L':
            index += 1
        elif command == 'ARC':
            finish = (float(path[index + 2]), float(path[index + 3]))
            points.extend(arc_points(points[-1], finish, float(path[index + 1]), MIL))
            index += 4
        elif isinstance(command, (int, float)):
            points.append((float(command), float(path[index + 1])))
            index += 2
        else:
            raise ValueError(f'Unsupported outline path operation {command!r}')
    if any(not math.isfinite(value) for point in points for value in point):
        raise ValueError('Non-finite outline coordinates')
    return [[(horizontal * MIL, vertical * MIL) for horizontal, vertical in points]]


def primitive_lines(item):
    if 'path' in item:
        return path_lines(item['path'])
    if item.get('primitive') == 'CIRCLE':
        return path_lines(['CIRCLE', item['centerX'], item['centerY'], item['radius']])
    if item.get('primitive') == 'R':
        return path_lines(['R', item['x'], item['y'], item['width'], item['height'], item.get('angle', 0), item.get('radius', 0)])
    path = [item['startX'], item['startY']]
    if item.get('primitive') == 'ARC' or 'arcAngle' in item:
        path += ['ARC', arc_sweep(item)]
    path += [item['endX'], item['endY']]
    return path_lines(path)


def distinct_lines(lines):
    selected, buckets = [], {}
    tolerance = JOIN_TOLERANCE_MM + 1e-12
    for line in sorted(lines, key=lambda item: (-item.length, item.bounds, item.wkb)):
        bounds = line.bounds
        cell = tuple(math.floor(value / tolerance) for value in bounds[:2])
        nearby = [entry for horizontal in range(cell[0] - 1, cell[0] + 2)
                  for vertical in range(cell[1] - 1, cell[1] + 2)
                  for entry in buckets.get((horizontal, vertical), [])]
        if not any(all(abs(first - second) <= tolerance for first, second in zip(bounds, other_bounds))
                   and line.is_closed == other.is_closed
                   and line.hausdorff_distance(other) <= tolerance
                   for other, other_bounds in nearby):
            selected.append(line)
            buckets.setdefault(cell, []).append((line, bounds))
    return selected


def normalized_linework(lines):
    closed = distinct_lines([line for line in lines if line.is_closed])
    opened = distinct_lines([line for line in lines if not line.is_closed])
    polygons, cuts, dangles, invalid = polygonize_full(opened)
    for polygon in polygons.geoms:
        closed.extend(LineString(ring) for ring in [polygon.exterior, *polygon.interiors])
    remaining = unary_union([cuts, dangles, invalid])
    polygons, cuts, dangles, invalid = polygonize_full(remaining)
    for polygon in polygons.geoms:
        closed.extend(LineString(ring) for ring in [polygon.exterior, *polygon.interiors])
    remaining = [cuts, dangles, invalid]
    return unary_union([*distinct_lines(closed), *remaining]), remaining


def assemble_outline(primitives):
    paths = [line for primitive in primitives for line in primitive_lines(primitive)]
    endpoints = sorted({tuple(point) for path in paths if path for point in (path[0], path[-1])})
    snapped, buckets = {}, {}
    for point in endpoints:
        cell = tuple(math.floor(value / (JOIN_TOLERANCE_MM + 1e-12)) for value in point)
        nearby = [other for horizontal in range(cell[0] - 1, cell[0] + 2)
                  for vertical in range(cell[1] - 1, cell[1] + 2)
                  for other in buckets.get((horizontal, vertical), [])
                  if math.dist(point, other) <= JOIN_TOLERANCE_MM + 1e-12]
        if nearby:
            snapped[point] = min(nearby, key=lambda other: (math.dist(point, other), other))
        else:
            snapped[point] = point
            buckets.setdefault(cell, []).append(point)
    lines, findings = [], []
    for index, path in enumerate(paths):
        if len(path) < 2:
            findings.append({'problem': 'degenerate outline primitive', 'primitive': index})
            continue
        points = [snapped[tuple(path[0])], *path[1:-1], snapped[tuple(path[-1])]]
        if len(set(points)) < 2:
            findings.append({'problem': 'degenerate outline primitive', 'primitive': index})
            continue
        lines.append(LineString(points))
    linework, unmatched = normalized_linework(lines)
    polygons, cuts, dangles, invalid = polygonize_full(linework)
    for label, geometry in [('unclosed outline linework', unary_union([cuts, dangles, *unmatched[:2]])),
                            ('invalid outline rings', invalid.union(unmatched[2]))]:
        if not geometry.is_empty:
            findings.append({'problem': label, 'length_mm': geometry.length,
                             'fragments': len(geometry.geoms) if hasattr(geometry, 'geoms') else 1})
    loops = []
    for polygon in polygons.geoms:
        loop = Polygon(polygon.exterior)
        if not any(loop.equals(other) for other in loops):
            loops.append(loop)
    outer = max(loops, key=lambda shape: shape.area) if loops else None
    cutouts = []
    for loop in loops:
        if loop is outer:
            continue
        if outer.contains(loop):
            cutouts.append(loop)
        else:
            findings.append({'problem': 'closed loop outside board', 'bounds_mm': loop.bounds})
    if outer is None:
        findings.append({'problem': 'no closed board outline'})
    return {'outer': outer, 'cutouts': cutouts, 'linework': linework, 'findings': findings,
            'primitive_count': len(primitives), 'loop_count': len(loops), 'join_tolerance_mm': JOIN_TOLERANCE_MM}


def board_outline(board):
    if 'outline_geometry' not in board:
        board['outline_geometry'] = assemble_outline(board['outlines'])
    return board['outline_geometry']


def outline_bounds(board):
    outline = board_outline(board)
    if outline['outer'] is not None:
        return outline['outer'].bounds
    if not outline['linework'].is_empty:
        return outline['linework'].bounds
    points = [pad['position_mm'] for pad in board['pads']]
    if not points:
        raise ValueError('No outline or pad coordinates to establish a drawing frame')
    return MultiPoint(points).envelope.buffer(3).bounds


def mounting_shapes(board, include_outline=True):
    holes = list(board_outline(board)['cutouts']) if include_outline else []
    candidates = [pad_hole_geometry(pad) for pad in board['pads'] if pad['local'].get('plated') is False]
    for item in board.get('solid_fills', []):
        if item['layerId'] == 12:
            candidates.append(path_geometry(item['path'], filled=True))
    for shape in candidates:
        if not shape.is_empty and not any(shape.hausdorff_distance(other) <= JOIN_TOLERANCE_MM for other in holes):
            holes.append(shape)
    return holes


def pad_drill(pad):
    local = pad['local']
    hole = local.get('hole')
    if local['layerId'] != 12 or not isinstance(hole, dict):
        return None
    width = float(hole.get('width') or 0) * MIL
    height = float(hole.get('height') or hole.get('width') or 0) * MIL
    if min(width, height) <= 0:
        return None
    return {'position_mm': pad['position_mm'], 'diameter_mm': min(width, height),
            'span_mm': max(width, height), 'name': f"{pad['refdes']}.{pad['pin']}",
            'npth': local.get('plated') is False}
