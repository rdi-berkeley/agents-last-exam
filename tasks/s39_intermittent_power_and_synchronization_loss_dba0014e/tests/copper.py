from collections import Counter, defaultdict

import numpy as np
from shapely import STRtree, get_coordinates, get_parts, linestrings, make_valid, points
from shapely.geometry import GeometryCollection, LineString, Polygon
from shapely.ops import unary_union

from board import curve_steps, path_points


CURVE_ERROR_MIL = 1e-5


def has_curves(path):
    return any(has_curves(item) if isinstance(item, list) else item in ('ARC', 'CIRCLE') for item in path)


def curve_uncertainty(fills):
    return max((int(has_curves(fill['path'])) + int(fill['lineWidth'] > 0) for fill in fills), default=0) * CURVE_ERROR_MIL


def stroke(geometry, width):
    radius = width / 2
    return geometry.buffer(radius, quad_segs=curve_steps(radius, 90, CURVE_ERROR_MIL)) if radius > 0 else GeometryCollection()


def filled_geometry(fills):
    pieces = []
    for fill in fills:
        source = fill['path']
        contours = source if source and isinstance(source[0], list) else [source]
        geometry = GeometryCollection()
        for contour in contours:
            points = path_points(contour, max_error=CURVE_ERROR_MIL)
            if not fill['fill'] and len(points) >= 2:
                pieces.append(stroke(LineString(points), fill['lineWidth']))
                continue
            if len(points) < 3:
                raise ValueError('Native copper inspection encountered an unsupported contour')
            polygon = make_valid(Polygon(points))
            geometry = geometry.symmetric_difference(polygon)
        if fill['fill']:
            pieces.append(geometry)
        if fill['fill'] and fill['lineWidth'] > 0:
            pieces.append(stroke(geometry.boundary, fill['lineWidth']))
    return unary_union(pieces)


def compare_rebuild(snapshots):
    before, after = defaultdict(list), defaultdict(list)
    for region in snapshots['before']:
        before[region['pour']].extend(region['fills'])
    for region in snapshots['after']:
        after[region['pour']].extend(region['fills'])
    results = []
    for region in snapshots['rebuilt']:
        identifier = region['id']
        saved = filled_geometry(before.get(identifier, []))
        rebuilt = filled_geometry(after.get(identifier, []))
        difference = saved.symmetric_difference(rebuilt)
        total_area = max(saved.area, rebuilt.area)
        saved_error = curve_uncertainty(before.get(identifier, []))
        rebuilt_error = curve_uncertainty(after.get(identifier, []))
        curve_area_bound = saved.length * saved_error + rebuilt.length * rebuilt_error
        distance = None
        if not saved.is_empty and not rebuilt.is_empty:
            distance = 0 if difference.is_empty else max(vertex_boundary_distance(saved, rebuilt), vertex_boundary_distance(rebuilt, saved))
        results.append({'region': identifier, 'native_rebuild_succeeded': region['success'],
                        'saved_area': saved.area, 'rebuilt_area': rebuilt.area,
                        'difference_area': difference.area,
                        'maximum_boundary_distance': distance,
                        'relative_difference': difference.area / total_area if total_area else 0,
                        'curve_error_mil': CURVE_ERROR_MIL,
                        'curve_area_bound_mil2': curve_area_bound,
                        'geometry_equivalent': saved.equals_exact(rebuilt, 1e-7, normalize=True) or
                                               (difference.area <= max(1e-6, total_area * 1e-7) and
                                                distance is not None and distance <= .01) or
                                               (difference.area <= curve_area_bound and distance is not None and
                                                distance <= saved_error + rebuilt_error)})
    return results


def check_copper(issued_pours, candidate_pours, native_regions, rebuilt):
    candidate_ids = set(candidate_pours)
    native_ids = [region['id'] for region in native_regions]
    rebuilt_ids = [region['region'] for region in rebuilt]
    inventory_complete = (len(native_ids) == len(candidate_ids) == len(rebuilt_ids) and
                          set(native_ids) == candidate_ids == set(rebuilt_ids))
    native_matches_saved = all(
        region['id'] in candidate_pours and
        (region['net'], region['layer']) ==
        (candidate_pours[region['id']]['netName'], candidate_pours[region['id']]['layerId'])
        for region in native_regions)
    required = Counter((region['netName'], region['layerId']) for region in issued_pours.values())
    nonempty = {region['region'] for region in rebuilt if region['saved_area'] > 0 and region['rebuilt_area'] > 0}
    available = Counter((region['netName'], region['layerId']) for identifier, region in candidate_pours.items()
                        if identifier in nonempty)
    coverage = [{'net': net, 'layer': layer, 'required': count, 'nonempty_candidates': available[net, layer]}
                for (net, layer), count in sorted(required.items())]
    original_roles_preserved = all(available[role] >= count for role, count in required.items())
    all_rebuilt = all(region['native_rebuild_succeeded'] and region['geometry_equivalent'] for region in rebuilt)
    return {'passed': bool(required) and inventory_complete and native_matches_saved and original_roles_preserved and all_rebuilt,
            'candidate_region_count': len(candidate_ids), 'native_region_count': len(native_ids),
            'rebuilt_region_count': len(rebuilt_ids), 'inventory_complete': inventory_complete,
            'native_matches_saved': native_matches_saved, 'original_roles_preserved': original_roles_preserved,
            'required_role_coverage': coverage, 'all_regions_rebuilt_and_equivalent': all_rebuilt}


def vertex_boundary_distance(source, target):
    segments = []
    for part in get_parts(target.boundary):
        coordinates = get_coordinates(part)
        if len(coordinates) >= 2:
            segments.extend(linestrings(np.stack([coordinates[:-1], coordinates[1:]], axis=1)))
    tree = STRtree(segments)
    _, distances = tree.query_nearest(points(get_coordinates(source.boundary)), all_matches=False, return_distance=True)
    return float(max(distances, default=0))
