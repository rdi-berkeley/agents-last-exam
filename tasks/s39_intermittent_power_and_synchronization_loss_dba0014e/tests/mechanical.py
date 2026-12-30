import math

from shapely import affinity, make_valid
from shapely.geometry import GeometryCollection, LineString, Point, Polygon
from shapely.ops import unary_union

from board import arc_points, curve_steps, path_points, transform


CURVE_ERROR_MIL = 1e-5
COORDINATE_ERROR_MIL = 1e-4
BOUNDARY_TOLERANCE_MIL = 2 * CURVE_ERROR_MIL + COORDINATE_ERROR_MIL
INVENTORY_LIMIT = 64


def contours(path):
    return path if path and isinstance(path[0], list) else [path]


def path_geometry(path, filled):
    pieces = []
    area = GeometryCollection()
    for contour in contours(path):
        points = path_points(contour, max_error=CURVE_ERROR_MIL)
        if len(points) < (3 if filled else 2):
            raise ValueError('Invalid mechanical path')
        if any(not math.isfinite(coordinate) for point in points for coordinate in point):
            raise ValueError('Non-finite mechanical coordinates')
        if filled:
            area = area.symmetric_difference(make_valid(Polygon(points)))
        else:
            if contour[0] in ('R', 'CIRCLE'):
                points.append(points[0])
            pieces.append(LineString(points))
    return area if filled else unary_union(pieces)


def drilled_hole(value):
    hole = value['hole']
    width, height = hole['width'], hole['height']
    if not all(math.isfinite(size) and size > 0 for size in (width, height)):
        raise ValueError('Invalid mechanical drill dimensions')
    if hole['holeType'] == 'ROUND':
        shape = path_geometry(['CIRCLE', 0, 0, width / 2], True)
    elif hole['holeType'] in ('SLOT', 'OVAL'):
        radius = min(width, height) / 2
        length = abs(width - height) / 2
        endpoints = [(-length, 0), (length, 0)] if width >= height else [(0, -length), (0, length)]
        centerline = LineString(endpoints) if length else Point(0, 0)
        shape = centerline.buffer(radius, quad_segs=curve_steps(radius, 90, CURVE_ERROR_MIL))
    else:
        raise RuntimeError(f"Unsupported native mechanical drill representation: {hole['holeType']}")
    shape = affinity.rotate(shape, value.get('padAngle', 0), origin=(0, 0))
    return affinity.translate(shape, value['centerX'], value['centerY'])


def placed(geometry, pose):
    if pose is None:
        return geometry
    origin, horizontal, vertical = transform([(0, 0), (1, 0), (0, 1)], pose)
    return affinity.affine_transform(geometry, [horizontal[0] - origin[0], vertical[0] - origin[0],
        horizontal[1] - origin[1], vertical[1] - origin[1], *origin])


def inspect_mechanical(documents, pcb, attributes):
    outlines, openings, inventory = [], [], []

    def collect(header, value, pose=None, parent=None):
        kind, layer = header['type'], value.get('layerId')
        if kind == 'CARC':
            kind = 'ARC'
        category = None
        if kind == 'PAD' and value.get('hole') and value.get('plated') is False:
            geometry = drilled_hole(value)
            category = 'opening'
        elif layer in (11, 12) and kind in ('FILL', 'POLY', 'LINE', 'ARC'):
            if kind in ('LINE', 'ARC'):
                start, end = (value['startX'], value['startY']), (value['endX'], value['endY'])
                points = arc_points(start, end, value['angle'], max_error=CURVE_ERROR_MIL) if kind == 'ARC' else [start, end]
                geometry = LineString(points)
            else:
                geometry = path_geometry(value['path'], kind == 'FILL')
            if layer == 11:
                category = 'outline'
                if kind == 'FILL':
                    geometry = geometry.boundary
            else:
                category = 'opening'
                if kind != 'FILL':
                    radius = value['width'] / 2
                    if not math.isfinite(radius) or radius <= 0:
                        raise ValueError('Invalid mechanical slot width')
                    geometry = geometry.buffer(radius, quad_segs=curve_steps(radius, 90, CURVE_ERROR_MIL))
        if category:
            geometry = placed(geometry, pose)
            (outlines if category == 'outline' else openings).append(geometry)
            inventory.append({'kind': kind, 'layer': layer, 'category': category,
                              'id': header.get('id'), 'parent': parent, 'bounds_mil': list(geometry.bounds)})

    for header, value in pcb['records']:
        collect(header, value)
        if header['type'] == 'COMPONENT':
            attrs = attributes.get(header['id'], {}) | value.get('attrs', {})
            footprint = documents.get(attrs.get('Footprint'))
            if footprint:
                for shape_header, shape in footprint['records']:
                    collect(shape_header, shape, value, attrs.get('Designator', header['id']))
    removed_material = unary_union(openings)
    boundary = unary_union([*outlines, removed_material.boundary if not removed_material.is_empty else GeometryCollection()])
    return {'boundary': boundary, 'inventory': inventory}


def compare_mechanical(before, after):
    original, revised = before['boundary'], after['boundary']
    if original.equals(revised):
        missing = added = GeometryCollection()
    elif original.is_empty or revised.is_empty:
        missing, added = original, revised
    else:
        missing = original.difference(revised.buffer(BOUNDARY_TOLERANCE_MIL, quad_segs=2))
        added = revised.difference(original.buffer(BOUNDARY_TOLERANCE_MIL, quad_segs=2))
    return {'equivalent': missing.is_empty and added.is_empty,
            'boundary_tolerance_mil': BOUNDARY_TOLERANCE_MIL, 'curve_error_mil': CURVE_ERROR_MIL,
            'original_inventory': before['inventory'][:INVENTORY_LIMIT], 'revised_inventory': after['inventory'][:INVENTORY_LIMIT],
            'original_feature_count': len(before['inventory']), 'revised_feature_count': len(after['inventory']),
            'inventory_selection': 'First 64 native mechanical primitives in each board; all geometry compared',
            'original_omitted_count': max(0, len(before['inventory']) - INVENTORY_LIMIT),
            'revised_omitted_count': max(0, len(after['inventory']) - INVENTORY_LIMIT),
            'original_boundary_length_mil': original.length, 'revised_boundary_length_mil': revised.length,
            'missing_boundary_length_mil': missing.length, 'added_boundary_length_mil': added.length,
            'missing_bounds_mil': list(missing.bounds) if not missing.is_empty else None,
            'added_bounds_mil': list(added.bounds) if not added.is_empty else None}
