import collections
import json
import math
import zipfile
from pathlib import Path


class InvalidProject(ValueError):
    pass


def read_project(path):
    try:
        with zipfile.ZipFile(path) as archive:
            names = [name for name in archive.namelist() if name.endswith('.epru')]
            if len(names) != 1:
                raise InvalidProject('Expected one native epru project stream')
            raw = archive.read(names[0]).decode('utf-8-sig')
    except (zipfile.BadZipFile, UnicodeDecodeError) as error:
        raise InvalidProject(str(error)) from error
    documents = {}
    records = None
    try:
        for line in raw.splitlines():
            if '||' not in line:
                continue
            header, content = line.split('||', 1)
            header = json.loads(header)
            content = content.removesuffix('|')
            if not content:
                continue
            value = json.loads(content)
            if header['type'] == 'DOCHEAD':
                records = []
                documents[value['uuid']] = {'head': value, 'records': records}
            elif records is not None:
                records.append((header, value))
        pcbs = [document for document in documents.values() if document['head']['docType'] == 'PCB']
        if len(pcbs) != 1:
            raise InvalidProject('The issued project has one PCB; submitted PCB cannot be identified')
        return documents, pcbs[0]
    except (json.JSONDecodeError, KeyError, TypeError) as error:
        raise InvalidProject(f'Invalid native project stream: {error}') from error


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False)


def curve_steps(radius, angle, max_error):
    maximum_step = min(math.radians(3), 4 * math.asin(math.sqrt(min(1, max_error / (2 * radius)))))
    return max(2, math.ceil(abs(math.radians(angle)) / maximum_step))


def arc_points(start, end, angle, *, max_error=None):
    if not angle or start == end:
        return [start, end]
    theta = math.radians(angle)
    chord = math.dist(start, end)
    radius = chord / (2 * abs(math.sin(theta / 2)))
    offset = chord / (2 * math.tan(theta / 2))
    center = ((start[0] + end[0]) / 2 - (end[1] - start[1]) / chord * offset,
              (start[1] + end[1]) / 2 + (end[0] - start[0]) / chord * offset)
    initial = math.atan2(start[1] - center[1], start[0] - center[0])
    count = max(2, math.ceil(abs(angle) / 3)) if max_error is None else curve_steps(radius, angle, max_error)
    return [start, *[(center[0] + radius * math.cos(initial + theta * index / count),
                     center[1] + radius * math.sin(initial + theta * index / count)) for index in range(1, count)], end]


def path_points(path, *, max_error=None):
    if not path:
        return []
    if isinstance(path[0], list):
        return [point for item in path for point in path_points(item, max_error=max_error)]
    if path[0] == 'R':
        left, top, width, height = path[1:5]
        return [(left, top), (left + width, top), (left + width, top - height), (left, top - height)]
    if path[0] == 'CIRCLE':
        center_x, center_y, radius = path[1:4]
        count = 64 if max_error is None or not radius else max(64, curve_steps(abs(radius), 360, max_error))
        return [(center_x + radius * math.cos(index * 2 * math.pi / count), center_y + radius * math.sin(index * 2 * math.pi / count)) for index in range(count)]
    points = []
    index = 0
    while index < len(path):
        token = path[index]
        if token in ('L', 'M'):
            index += 1
        elif token == 'ARC' and points:
            angle, end_x, end_y = path[index + 1:index + 4]
            points.extend(arc_points(points[-1], (end_x, end_y), angle, max_error=max_error)[1:])
            index += 4
        elif isinstance(token, (float, int)) and index + 1 < len(path) and isinstance(path[index + 1], (float, int)):
            points.append((token, path[index + 1]))
            index += 2
        else:
            return []
    return points


def transform(points, pose):
    theta = math.radians(pose['angle'])
    cosine, sine = math.cos(theta), math.sin(theta)
    mirror = -1 if pose['layerId'] == 2 else 1
    return [(pose['x'] + mirror * point[0] * cosine - point[1] * sine,
             pose['y'] + mirror * point[0] * sine + point[1] * cosine) for point in points]


def inspect(path):
    try:
        return inspect_records(path)
    except InvalidProject:
        raise
    except (KeyError, TypeError, ValueError, IndexError, ZeroDivisionError, OverflowError) as error:
        raise InvalidProject(f'Malformed native primitive: {error}') from error


def inspect_records(path):
    from interfaces import interface_semantics
    from mechanical import inspect_mechanical
    from shapely import affinity
    from shapely.geometry import LineString, Point, Polygon, box

    documents, pcb = read_project(path)
    attributes = {}
    for header, value in pcb['records']:
        if header['type'] == 'ATTR':
            attributes.setdefault(value['parentId'], {})[value['key']] = value['value']
    result = {'uuid': pcb['head']['uuid'], 'components': {}, 'pads': {}, 'rules': {}, 'pairs': {},
              'outline': [], 'lengths': collections.defaultdict(float), 'widths': collections.defaultdict(list),
              'traces': [], 'drops': [], 'pours': {}, 'filled': {}, 'counts': collections.Counter(), 'body_points': {},
              'reference_nets': {}, 'external_interfaces': {}, 'component_footprints': {}, 'component_values': {}, 'conductor_geometry': {}}
    result['mechanical'] = inspect_mechanical(documents, pcb, attributes)
    identifiers = {}
    for header, value in pcb['records']:
        if header['type'] == 'COMPONENT':
            identifier = header['id']
            attrs = attributes.get(identifier, {}) | value.get('attrs', {})
            designator = attrs.get('Designator', identifier)
            identifiers[identifier] = designator
            footprint = documents.get(attrs.get('Footprint'))
            body = []
            if footprint:
                for shape_header, shape in footprint['records']:
                    if shape_header['type'] == 'PAD' and shape.get('defaultPad'):
                        pad = shape['defaultPad']
                        width, height = pad.get('width', 0), pad.get('height', 0)
                        if width > 0 and height > 0:
                            if pad['padType'] in ('ELLIPSE', 'CIRCLE'):
                                geometry = affinity.scale(Point(0, 0).buffer(1), width / 2, height / 2)
                            elif pad['padType'] == 'OVAL':
                                horizontal = width >= height
                                length = abs(width - height) / 2
                                endpoints = [(-length, 0), (length, 0)] if horizontal else [(0, -length), (0, length)]
                                geometry = LineString(endpoints).buffer(min(width, height) / 2)
                            else:
                                geometry = box(-width / 2, -height / 2, width / 2, height / 2)
                            geometry = affinity.rotate(geometry, shape.get('padAngle', 0), origin=(0, 0))
                            geometry = affinity.translate(geometry, shape['centerX'], shape['centerY'])
                            result['conductor_geometry'][identifier + shape_header['id']] = Polygon(transform(list(geometry.exterior.coords), value))
                    if shape.get('layerId') == 48 and shape_header['type'] in ('POLY', 'FILL'):
                        points = path_points(shape.get('path', []))
                        if points:
                            body.append(transform(points, value))
            result['body_points'][designator] = body
            flattened = [point for contour in body for point in contour]
            result['components'][designator] = {
                'id': identifier, 'pose': [value[key] for key in ('x', 'y', 'angle', 'layerId')],
                'attributes': attrs,
                'body_bounds_mil': [min(point[0] for point in flattened), min(point[1] for point in flattened),
                                    max(point[0] for point in flattened), max(point[1] for point in flattened)] if flattened else None,
            }
            result['component_values'][designator] = attrs.get('Value')
            result['component_footprints'][designator] = footprint['records'] if footprint else []
            semantics = interface_semantics(documents, attrs)
            if semantics:
                result['external_interfaces'][designator] = semantics
    for header, value in pcb['records']:
        kind = header['type']
        identifier = header.get('id')
        result['counts'][kind] += 1
        if kind == 'PAD_NET':
            parts = json.loads(identifier)
            result['pads'][canonical([identifiers.get(parts[1], parts[1]), *parts[2:]])] = value['padNet']
            result['reference_nets'][parts[1] + str(parts[3])] = value['padNet']
        if kind in ('RULE', 'RULE_SELECTOR', 'RULE_TEMPLATE', 'LAYER_PHYS'):
            result['rules'][canonical([kind, identifier])] = value
        if kind in ('LINE', 'POLY', 'FILL', 'ARC') and value.get('layerId') == 11:
            result['outline'].append([kind, value])
        if kind == 'NET' and value.get('differentialName'):
            result['pairs'][identifier] = [value['differentialName'], value['isPositiveNet']]
        if kind in ('LINE', 'ARC') and value.get('netName', '').startswith('SYNC_'):
            start = (value['startX'], value['startY'])
            end = (value['endX'], value['endY'])
            length = math.dist(start, end)
            if kind == 'ARC' and value['angle']:
                theta = abs(math.radians(value['angle']))
                length *= theta / (2 * math.sin(theta / 2))
            if not math.isfinite(length):
                raise InvalidProject('Non-finite routed length')
            result['lengths'][value['netName']] += length
            result['widths'][value['netName']].append(value['width'])
            result['traces'].append({'kind': kind, 'id': identifier, **value})
        if kind == 'TEARDROP':
            result['drops'].append({'id': identifier, **value})
        if kind in ('LINE', 'ARC', 'VIA', 'FILL', 'PAD') and 'netName' in value:
            result['reference_nets'][identifier] = value['netName']
            if kind in ('LINE', 'ARC'):
                endpoints = [(value['startX'], value['startY']), (value['endX'], value['endY'])]
                points = arc_points(*endpoints, value['angle']) if kind == 'ARC' else endpoints
                result['conductor_geometry'][identifier] = LineString(points).buffer(value['width'] / 2)
            elif kind == 'VIA':
                result['conductor_geometry'][identifier] = Point(value['centerX'], value['centerY']).buffer(value['viaDiameter'] / 2)
        if kind == 'POUR':
            result['pours'][identifier] = value
        if kind == 'POURED':
            result['filled'][identifier] = value
    result['schematic'] = sorted(canonical([document['head']['docType'], header.get('id'), header['type'], value])
                                 for document in documents.values() if document['head']['docType'] in ('SCH', 'SCH_PAGE', 'BOARD')
                                 for header, value in document['records'] if header['type'] not in ('META', 'META_MODIFY', 'RULE'))
    return result


def compare(before, after):
    from identity import compare_endpoints, compare_schematic, component_pads, match_components
    from interfaces import compare_interfaces
    from mechanical import compare_mechanical
    from shapely.geometry import Polygon
    from shapely.ops import unary_union

    correspondence = match_components(before, after)
    matched = {name: entry['candidate'] for name, entry in correspondence.items()}
    unmatched = sorted(after['components'].keys() - {name for name in matched.values() if name is not None})
    component_changes = {}
    for name in sorted(before['components']):
        old, new = before['components'][name], after['components'].get(matched[name])
        if old is None or new is None or old['pose'] != new['pose']:
            component_changes[name] = [old['pose'] if old else None, new['pose'] if new else None]
    focus = {}
    for name in ('CN1', 'R12', 'R13'):
        focus[name] = [before['components'].get(name), after['components'].get(matched.get(name))]
    margins = []
    for state, names in ((before, {name: name for name in before['components']}), (after, matched)):
        connector = state['components'].get(names.get('CN1'))
        state_margins = {}
        for name in ('R12', 'R13'):
            part = state['components'].get(names.get(name))
            if connector and part and connector['body_bounds_mil'] and part['body_bounds_mil']:
                left, bottom, right, top = connector['body_bounds_mil']
                body_left, body_bottom, body_right, body_top = part['body_bounds_mil']
                state_margins[name] = {
                    'lateral_header_proxy_mm': max(left - body_right, body_left - right) * .0254,
                    'top_side': part['pose'][3] == connector['pose'][3],
                    'body_bounds_mil': part['body_bounds_mil'],
                    'header_bounds_mil': connector['body_bounds_mil'],
                    'note': 'Lateral proxy alone does not decide alternate mating bodies, sides or three-dimensional separation.',
                }
        margins.append(state_margins)
    bodies = {}
    for name, contours in after['body_points'].items():
        polygons = [Polygon(points) for points in contours if len(points) >= 3]
        polygons = [polygon for polygon in polygons if polygon.is_valid and polygon.area > 0]
        if polygons:
            bodies[name] = unary_union(polygons)
    neighbors = {}
    unknown_neighbors = {}
    for name in ('R12', 'R13'):
        candidate_name = matched.get(name)
        focus_pose = after['components'].get(candidate_name, {}).get('pose')
        unknown_neighbors[name] = [other for other, part in after['components'].items()
            if focus_pose and other not in bodies and part['pose'][3] == focus_pose[3] and
            math.dist(part['pose'][:2], focus_pose[:2]) < 600]
        if candidate_name not in bodies:
            neighbors[name] = {'unknown_body': True}
            continue
        same_side = {other: polygon for other, polygon in bodies.items() if other != candidate_name and
                     after['components'][other]['pose'][3] == after['components'][candidate_name]['pose'][3]}
        nearest = sorted((bodies[candidate_name].distance(polygon), other, bodies[candidate_name].intersection(polygon).area)
                         for other, polygon in same_side.items())[:8]
        neighbors[name] = [{'part': other, 'gap_mm': gap * .0254, 'overlap_mm2': area * .0254 ** 2} for gap, other, area in nearest]
    skews = {suffix or 'board': abs(after['lengths'].get('SYNC_P' + suffix, 0) - after['lengths'].get('SYNC_N' + suffix, 0))
             for suffix in ('', '_WRIST', '_HAND')}
    drops = {net: [drop for drop in after['drops'] if drop['netName'] == net] for net in sorted(after['lengths'])}
    drop_attachments = {}
    for net, values in drops.items():
        drop_attachments[net] = []
        for drop in values:
            points = path_points(drop['path'])
            polygon = Polygon(points) if len(points) >= 3 else None
            drop_attachments[net].append({'id': drop['id'], 'refs': drop['refs'],
                'resolved_nets': [after['reference_nets'].get(identifier) for identifier in drop['refs']],
                'positive_copper_area': polygon is not None and polygon.is_valid and polygon.area > 0,
                'attachment_distances_mil': [polygon.distance(after['conductor_geometry'][identifier])
                    if polygon is not None and polygon.is_valid and identifier in after['conductor_geometry'] else None
                    for identifier in drop['refs']],
                'layer': drop['layerId']})
    interfaces = compare_interfaces(before, after, correspondence)
    endpoint_changes = compare_endpoints(before, after, correspondence)
    schematic = compare_schematic(before, after, correspondence)
    candidate_pads = component_pads(after)
    return {
        'units': 'CAD positions and routed centerline lengths: mil; physical gaps: mm',
        'component_correspondence': correspondence, 'unmatched_candidate_components': unmatched,
        'missing_focus_components': [name for name in ('CN1', 'R12', 'R13') if matched.get(name) is None],
        'focus_components': focus, 'changed_poses': component_changes, 'nominal_proxy_margins': margins,
        'nearby_body_geometry': neighbors, 'unknown_nearby_bodies': unknown_neighbors,
        'lengths_before': dict(before['lengths']), 'lengths_after': dict(after['lengths']),
        'skews_mil': skews, 'width_ranges_mil': {net: [min(values), max(values)] for net, values in after['widths'].items()},
        'equal_rules': before['rules'] == after['rules'], 'equal_pairs': before['pairs'] == after['pairs'],
        'pairs': after['pairs'], 'equal_pad_networks': not endpoint_changes,
        'pad_network_changes': endpoint_changes,
        'equal_outline': sorted(map(canonical, before['outline'])) == sorted(map(canonical, after['outline'])),
        'mechanical_geometry': compare_mechanical(before['mechanical'], after['mechanical']),
        'external_interfaces': interfaces,
        'interface_poses_unchanged': {name: entry['equivalent'] for name, entry in interfaces.items()},
        'equal_population': not unmatched and all(name is not None for name in matched.values()),
        'equal_schematic_electrical_records': schematic['equivalent'], 'schematic_comparison': schematic,
        'teardrops_on_sync': drops, 'teardrop_attachments': drop_attachments, 'pour_count': len(after['pours']),
        'filled_count': len(after['filled']), 'nonempty_fills': sum(bool(value.get('pourFill')) for value in after['filled'].values()),
        'rules_changed': [key for key in before['rules'].keys() | after['rules'].keys() if before['rules'].get(key) != after['rules'].get(key)],
        'link_pad_nets': {name: sorted(net for number, net in candidate_pads.get(matched.get(name), ())) for name in ('R12', 'R13')},
        'interface_footprints_unchanged': bool(interfaces) and all(entry['equivalent'] for entry in interfaces.values()),
        'component_value_changes': {name: [before['component_values'].get(name), after['component_values'].get(matched[name])]
                                  for name in before['components']
                                  if before['component_values'].get(name) != after['component_values'].get(matched[name])},
    }


def render_local(state, target, center_names=('CN1', 'R12', 'R13')):
    from PIL import Image, ImageDraw
    chosen = [state['components'][name]['pose'] for name in center_names if name in state['components']]
    if not chosen:
        return False
    min_x, max_x = min(item[0] for item in chosen) - 300, max(item[0] for item in chosen) + 300
    min_y, max_y = min(item[1] for item in chosen) - 180, max(item[1] for item in chosen) + 180
    width, height = 1500, 900
    scale = min((width - 70) / (max_x - min_x), (height - 70) / (max_y - min_y))
    def point(position):
        return (35 + (position[0] - min_x) * scale, height - 35 - (position[1] - min_y) * scale)
    image = Image.new('RGB', (width, height), 'white')
    drawing = ImageDraw.Draw(image)
    drawing.text((10, 8), 'Native CAD body outlines (layer 48) and synchronization copper; coordinates mil', fill='black')
    for trace in state['traces']:
        positions = [(trace['startX'], trace['startY']), (trace['endX'], trace['endY'])]
        if trace['kind'] == 'ARC':
            positions = arc_points(*positions, trace['angle'])
        drawing.line([point(position) for position in positions], fill='#dc6c6c' if trace['layerId'] == 1 else '#7e89dc', width=max(1, int(trace['width'] * scale)))
    for name, contours in state['body_points'].items():
        for contour in contours:
            if contour:
                drawing.line([point(position) for position in [*contour, contour[0]]], fill='#111111' if name in center_names else '#6f8e79', width=3 if name in center_names else 1)
        pose = state['components'][name]['pose']
        if min_x < pose[0] < max_x and min_y < pose[1] < max_y:
            drawing.text(point(pose[:2]), f'{name} ({pose[0]:.4f},{pose[1]:.4f}) L{pose[3]}', fill='black')
    image.save(target)
    return True
