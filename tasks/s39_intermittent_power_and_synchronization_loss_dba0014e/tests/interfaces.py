import collections
import math
import re

from shapely import affinity
from shapely.geometry import GeometryCollection, LineString, Point, box
from shapely.ops import unary_union

from board import arc_points, curve_steps
from mechanical import BOUNDARY_TOLERANCE_MIL, CURVE_ERROR_MIL, drilled_hole, path_geometry, placed


CONNECTOR = re.compile(r'\b(?:connector|conn|hdr|header|socket|receptacle|terminal block)\b', re.IGNORECASE)


def interface_semantics(documents, attributes):
    evidence = []
    for category in ('Device', 'Footprint'):
        document = documents.get(attributes.get(category))
        if document is None:
            continue
        for header, value in document['records']:
            if header['type'] != 'META':
                continue
            for field in ('title', 'tags', 'description'):
                values = value.get(field, [])
                values = values if isinstance(values, list) else [values]
                for text in values:
                    if isinstance(text, str) and CONNECTOR.search(text.replace('_', ' ')):
                        evidence.append({'document': category, 'uuid': document['head']['uuid'],
                                         'field': field, 'value': text})
    return evidence


def pad_geometry(value):
    pad = value['defaultPad']
    width, height = pad['width'], pad['height']
    if not all(math.isfinite(size) and size > 0 for size in (width, height)):
        raise ValueError('Invalid interface pad dimensions')
    kind = pad['padType']
    radius = max(width, height) / 2
    segments = curve_steps(radius, 90, CURVE_ERROR_MIL)
    if kind in ('ELLIPSE', 'CIRCLE'):
        geometry = affinity.scale(Point(0, 0).buffer(1, quad_segs=segments), width / 2, height / 2)
    elif kind == 'OVAL':
        length = abs(width - height) / 2
        endpoints = [(-length, 0), (length, 0)] if width >= height else [(0, -length), (0, length)]
        geometry = (LineString(endpoints) if length else Point(0, 0)).buffer(min(width, height) / 2, quad_segs=segments)
    elif kind == 'RECT' and not pad.get('radius', 0):
        geometry = box(-width / 2, -height / 2, width / 2, height / 2)
    else:
        return None
    geometry = affinity.rotate(geometry, value.get('padAngle', 0), origin=(0, 0))
    return affinity.translate(geometry, value['centerX'], value['centerY'])


def interface_drill(value):
    hole = dict(value['hole'])
    if hole['holeType'] == 'ROUND' and hole['width'] != hole['height']:
        hole['holeType'] = 'SLOT'
    geometry = drilled_hole({**value, 'hole': hole, 'centerX': 0, 'centerY': 0,
                             'padAngle': value.get('relativeAngle', 0)})
    geometry = affinity.translate(geometry, value.get('padOffsetX', 0), value.get('padOffsetY', 0))
    geometry = affinity.rotate(geometry, value.get('padAngle', 0), origin=(0, 0))
    return affinity.translate(geometry, value['centerX'], value['centerY'])


def footprint_geometry(records, pose):
    groups = collections.defaultdict(list)
    unsupported = []
    for header, value in records:
        kind, layer = header['type'], value.get('layerId')
        effective_layer = 3 - layer if pose['layerId'] == 2 and layer in (1, 2) else layer
        if kind == 'PAD':
            identity = ('pad', str(value.get('num', '')), effective_layer, value.get('plated'))
            geometry = pad_geometry(value) if value.get('defaultPad') else None
            if geometry is None or value.get('specialPad'):
                unsupported.append({'kind': kind, 'id': header.get('id'), 'value': value})
            if geometry is not None:
                groups[identity].append(placed(geometry, pose))
            if value.get('hole'):
                if value['hole']['holeType'] in ('ROUND', 'SLOT', 'OVAL'):
                    drill = placed(interface_drill(value), pose)
                    groups[('drill', *identity[1:])].append(drill)
                    groups[('drill-centers',)].append(drill.centroid)
                else:
                    unsupported.append({'kind': 'drill', 'id': header.get('id'), 'value': value['hole']})
        elif kind == 'VIA':
            for category, diameter in (('via', value['viaDiameter']), ('via-drill', value['holeDiameter'])):
                geometry = path_geometry(['CIRCLE', value['centerX'], value['centerY'], diameter / 2], True)
                groups[(category,)].append(placed(geometry, pose))
        elif layer in (10, 11, 12, 48):
            if kind in ('POLY', 'FILL'):
                geometry = path_geometry(value['path'], kind == 'FILL')
                if kind == 'FILL':
                    geometry = geometry.boundary
            elif kind in ('LINE', 'ARC', 'CARC'):
                start, end = (value['startX'], value['startY']), (value['endX'], value['endY'])
                points = arc_points(start, end, value['angle'], max_error=CURVE_ERROR_MIL) if kind != 'LINE' else [start, end]
                geometry = LineString(points)
            else:
                unsupported.append({'kind': kind, 'id': header.get('id'), 'value': value})
                continue
            groups[('body' if layer == 48 else 'mechanical', layer)].append(placed(geometry, pose))
    return {key: unary_union(values) for key, values in groups.items()}, unsupported


def geometry_difference(original, revised):
    if original.equals(revised):
        missing = added = GeometryCollection()
    else:
        missing = original.difference(revised.buffer(BOUNDARY_TOLERANCE_MIL))
        added = revised.difference(original.buffer(BOUNDARY_TOLERANCE_MIL))
    return {'equivalent': missing.is_empty and added.is_empty,
            'original_bounds_mil': list(original.bounds) if not original.is_empty else None,
            'revised_bounds_mil': list(revised.bounds) if not revised.is_empty else None,
            'missing_bounds_mil': list(missing.bounds) if not missing.is_empty else None,
            'added_bounds_mil': list(added.bounds) if not added.is_empty else None}


def compare_interfaces(before, after, correspondence=None):
    if correspondence is None:
        from identity import match_components
        correspondence = match_components(before, after)
    result = {}
    for name, semantics in before['external_interfaces'].items():
        original = before['components'][name]
        matched_name = correspondence[name]['candidate']
        revised = after['components'].get(matched_name)
        entry = {'issued_semantics': semantics, 'candidate_component': matched_name,
                 'original_pose': original['pose'], 'revised_pose': revised['pose'] if revised else None,
                 'geometry_tolerance_mil': BOUNDARY_TOLERANCE_MIL, 'equivalent': False}
        result[name] = entry
        if revised is None:
            entry['reason'] = 'Required issued interface is absent or cannot be matched; review equivalent replacements.'
            continue
        shapes = []
        unsupported = []
        for state, component, component_name in ((before, original, name), (after, revised, matched_name)):
            pose = dict(zip(('x', 'y', 'angle', 'layerId'), component['pose']))
            geometry, unknown = footprint_geometry(state['component_footprints'].get(component_name, []), pose)
            shapes.append(geometry)
            unsupported.append(unknown)
        original_shapes, revised_shapes = shapes
        changes = []
        for identity in sorted(original_shapes.keys() | revised_shapes.keys(), key=str):
            difference = geometry_difference(original_shapes.get(identity, GeometryCollection()),
                                             revised_shapes.get(identity, GeometryCollection()))
            if not difference['equivalent']:
                changes.append({'feature': list(identity), **difference})
        entry.update(board_side_unchanged=original['pose'][3] == revised['pose'][3],
                     angle_delta_degrees=(revised['pose'][2] - original['pose'][2] + 180) % 360 - 180,
                     anchor_delta_mil=[revised['pose'][index] - original['pose'][index] for index in (0, 1)],
                     original_feature_count=len(original_shapes), revised_feature_count=len(revised_shapes),
                     changed_feature_count=len(changes), changed_features=changes[:64],
                     unsupported_counts=[len(values) for values in unsupported],
                     unsupported_features=[values[:8] for values in unsupported],
                     evidence_selection='All required issued interfaces and all mating features compared; first 64 changed features and first 8 unsupported features per side shown.')
        entry['equivalent'] = bool(original_shapes) and entry['board_side_unchanged'] and not changes and not any(unsupported)
        entry['mating_position_regression'] = not entry['board_side_unchanged'] or (
            not any(unsupported) and ('drill-centers',) in original_shapes and
            ('drill-centers',) in revised_shapes and any(change['feature'] == ['drill-centers'] for change in changes))
    return result
