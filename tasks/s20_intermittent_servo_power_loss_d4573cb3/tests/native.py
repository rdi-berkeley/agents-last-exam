import collections
import hashlib
import json
import math
import zipfile
from pathlib import Path

from PIL import Image, ImageDraw


MIL = 0.0254
COPPER = {'LINE', 'ARC', 'VIA', 'POUR', 'POURED', 'FILL', 'TEARDROP'}
MECHANICAL = {'POLY', 'LINE', 'ARC', 'CIRCLE', 'REGION', 'PAD'}


class CandidateError(ValueError):
    pass


def signature(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def reject_constant(value):
    raise CandidateError(f'Non-finite native number: {value}')


def normalize(value):
    if isinstance(value, dict):
        return {key: normalize(item) for key, item in sorted(value.items())
                if key not in {'locked', 'zIndex', 'groupId', 'groupID', 'partitionId'}}
    if isinstance(value, (list, tuple)):
        return [normalize(item) for item in value]
    if isinstance(value, float):
        if not math.isfinite(value):
            raise CandidateError('Non-finite native geometry')
        return round(value, 4)
    return value


def close_values(first, second):
    if isinstance(first, (int, float)) and isinstance(second, (int, float)):
        return math.isclose(first, second, abs_tol=0.001 / MIL, rel_tol=0)
    if isinstance(first, dict) and isinstance(second, dict):
        return first.keys() == second.keys() and all(close_values(first[key], second[key]) for key in first)
    if isinstance(first, list) and isinstance(second, list):
        return len(first) == len(second) and all(close_values(left, right) for left, right in zip(first, second))
    return first == second


def load_project(path):
    documents = {}
    try:
        with zipfile.ZipFile(path) as archive:
            members = [name for name in archive.namelist() if name.endswith('.epru')]
            if not members or not any(name.endswith('project2.json') for name in archive.namelist()):
                raise CandidateError('Not a complete EasyEDA epro2 project archive')
            for name in members:
                current = None
                client = ''
                with archive.open(name) as stream:
                    for raw in stream:
                        line = raw.decode('utf-8-sig').strip()
                        if not line:
                            continue
                        if '||' not in line:
                            raise CandidateError('Invalid native log record')
                        outer, body = line.split('||', 1)
                        meta = json.loads(outer, parse_constant=reject_constant)
                        body = body[:-1] if body.endswith('|') else body
                        value = json.loads(body, parse_constant=reject_constant) if body else None
                        if not isinstance(meta, dict) or 'type' not in meta:
                            raise CandidateError('Native record has no type')
                        if meta['type'] in ('DOCHEAD', 'DOCTYPE'):
                            if not isinstance(value, dict) or not {'uuid', 'docType'} <= value.keys():
                                raise CandidateError('Invalid native document header')
                            current = documents.setdefault(value['uuid'], {'head': value, 'records': {}, 'versions': {}})
                            client = value.get('client', '')
                            continue
                        if current is None:
                            raise CandidateError('Native record before document header')
                        kind = meta['type']
                        identity = str(meta.get('id', kind))
                        version = (meta.get('ticket', 0), client)
                        key = (kind, identity)
                        previous = current['versions'].get(key)
                        if previous and (previous[0] > version[0] or (previous[0] == version[0] and previous[1] < client)):
                            continue
                        current['versions'][key] = version
                        if kind == 'DELETE_DOC':
                            current['deleted'] = True
                        if value in ('', None):
                            current['records'].pop(key, None)
                        else:
                            current['records'][key] = value
    except (zipfile.BadZipFile, UnicodeDecodeError, json.JSONDecodeError, EOFError) as error:
        raise CandidateError(f'Unreadable native project: {error}') from error
    documents = {key: value for key, value in documents.items() if not value.get('deleted')}
    if not any(doc['head']['docType'] == 'PCB' for doc in documents.values()):
        raise CandidateError('No PCB in editable project')
    return documents


def records(document, kind):
    return {identity: value for (record_type, identity), value in document['records'].items() if record_type == kind}


def components(document, project):
    attrs = collections.defaultdict(dict)
    for value in records(document, 'ATTR').values():
        if {'parentId', 'key', 'value'} <= value.keys():
            attrs[value['parentId']][value['key']] = value['value']
    result = {}
    for identity, value in records(document, 'COMPONENT').items():
        designator = attrs[identity].get('Designator', identity)
        footprint_id = attrs[identity].get('Footprint')
        footprint = project.get(footprint_id)
        result[designator] = {
            'id': identity, 'x_mm': value.get('x', 0) * MIL,
            'y_mm': value.get('y', 0) * MIL, 'angle': value.get('angle', 0),
            'layer': value.get('layerId'), 'footprint_id': footprint_id,
            'footprint_signature': signature(normalize(sorted(footprint['records'].items()))) if footprint else None,
            'name': value.get('attrs', {}).get('Name'), 'value': value.get('attrs', {}).get('Value'),
            'footprint_pads': [value for key, value in sorted(records(footprint, 'PAD').items())] if footprint else [],
        }
    return result


def pad_map(document, component_map):
    names = {value['id']: key for key, value in component_map.items()}
    result = {}
    for identity, value in records(document, 'PAD_NET').items():
        key = json.loads(identity)
        if len(key) < 4:
            raise CandidateError('Invalid pad-net key')
        if key[1] in names:
            result[f'{names[key[1]]}.{key[2]}'] = value.get('padNet', '')
    return result


def simplify(value, limit=2000):
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True)
    if len(encoded) <= limit:
        return value
    if isinstance(value, dict):
        result = {key: item for key, item in value.items() if key not in {'path', 'pourFill', 'poly', 'polygon', 'pinSwapInfo'}}
        result['geometry_sha256'] = signature(value)
        result['encoded_characters'] = len(encoded)
        return result
    return {'sha256': signature(value), 'encoded_characters': len(encoded)}


def board_label(document):
    title = records(document, 'META').get('META', {}).get('title', '')
    if 'arm' in title.lower():
        return 'Arm'
    if 'hand' in title.lower():
        return 'Hand'
    return title or document['head']['uuid']


def boards(project):
    return {board_label(doc): doc for doc in project.values() if doc['head']['docType'] == 'PCB'}


def mechanical(document):
    result = []
    for (kind, identity), value in document['records'].items():
        if kind in MECHANICAL and (value.get('layerId') == 11 or (kind == 'PAD' and value.get('hole') and not value.get('plated'))):
            result.append([kind, normalize(value)])
    return sorted(result, key=lambda item: json.dumps(item, sort_keys=True))


def copper_by_net(document):
    pours = records(document, 'POUR')
    result = collections.defaultdict(dict)
    for (kind, identity), value in document['records'].items():
        if kind not in COPPER:
            continue
        net = value.get('netName', '')
        if kind == 'POURED':
            parent = json.loads(identity)[1]
            net = pours.get(parent, {}).get('netName', '')
        result[net][(kind, identity)] = normalize(value)
    return result


def compare_boards(baseline, candidate, expected_maps):
    before_boards, after_boards = boards(baseline), boards(candidate)
    result = {'boards': {}, 'missing_boards': [], 'document_counts': dict(collections.Counter(doc['head']['docType'] for doc in candidate.values()))}
    for label, before in before_boards.items():
        after = after_boards.get(label)
        if after is None:
            after = next((doc for doc in after_boards.values() if doc['head']['uuid'] == before['head']['uuid']), None)
        if after is None:
            result['missing_boards'].append(label)
            continue
        before_components = components(before, baseline)
        after_components = components(after, candidate)
        component_changes = []
        for name in sorted(before_components.keys() | after_components.keys()):
            left, right = before_components.get(name), after_components.get(name)
            if left != right:
                component_changes.append({'designator': name, 'before': left, 'after': right})
        before_pads = pad_map(before, before_components)
        after_pads = pad_map(after, after_components)
        expected = {f'{name}.{pin}': net for name, pins in expected_maps[label]['schematic_pin_map'].items() for pin, net in pins.items()}
        mismatches = [{'pad': key, 'schematic': expected[key], 'pcb': after_pads.get(key)} for key in sorted(expected) if after_pads.get(key) != expected[key]]
        extra_pads = [{'pad': key, 'pcb': after_pads[key]} for key in sorted(after_pads.keys() - expected.keys()) if after_pads[key]]
        before_copper, after_copper = copper_by_net(before), copper_by_net(after)
        copper = {}
        changed_records = []
        for net in sorted(before_copper.keys() | after_copper.keys()):
            left, right = before_copper[net], after_copper[net]
            changed = [(key, left.get(key), right.get(key)) for key in sorted(left.keys() | right.keys()) if left.get(key) != right.get(key)]
            copper[net] = {'before_objects': len(left), 'after_objects': len(right), 'changed_objects': len(changed),
                           'changed_types': dict(collections.Counter(key[0] for key, old, new in changed)),
                           'before_min_track_mm': min((item.get('width', 1e9) * MIL for key, item in left.items() if key[0] in {'LINE', 'ARC'}), default=None),
                           'after_min_track_mm': min((item.get('width', 1e9) * MIL for key, item in right.items() if key[0] in {'LINE', 'ARC'}), default=None)}
            for key, old, new in changed:
                changed_records.append({'type': key[0], 'id': key[1], 'net': net, 'before': simplify(old), 'after': simplify(new)})
        rules = lambda doc: {str(key): normalize(value) for key, value in doc['records'].items() if key[0] in {'RULE', 'RULE_TEMPLATE', 'RULE_SELECTOR', 'LAYER_PHYS', 'REGION'}}
        affected = {entry['designator'] for entry in component_changes}
        net_components = collections.defaultdict(set)
        for key, net in before_pads.items():
            net_components[net].add(key.split('.')[0])
        for entry in changed_records:
            affected.update(net_components[entry['net']])
        affected_pads = {key: {'before': before_pads.get(key), 'after': after_pads.get(key), 'schematic': expected.get(key)}
                         for key in sorted(before_pads.keys() | after_pads.keys()) if key.split('.')[0] in affected}
        result['boards'][label] = {
            'native_uuid': after['head']['uuid'], 'component_count_before': len(before_components),
            'component_count_after': len(after_components), 'component_changes': component_changes,
            'placement_changes': [name for name in sorted(before_components.keys() & after_components.keys())
                                  if not all(math.isclose(before_components[name][key], after_components[name][key], abs_tol=0.001, rel_tol=0)
                                             for key in ('x_mm', 'y_mm', 'angle', 'layer'))],
            'missing_components': sorted(before_components.keys() - after_components.keys()),
            'mechanical_before': mechanical(before), 'mechanical_after': mechanical(after),
            'mechanical_equal_0_001mm': close_values(mechanical(before), mechanical(after)),
            'rules_stack_keepouts_equal': rules(before) == rules(after),
            'expected_schematic_pads': len(expected), 'pcb_pad_count': len(after_pads),
            'schematic_mismatches': mismatches, 'extra_connected_pads': extra_pads,
            'affected_pad_comparisons': affected_pads, 'copper_by_net': copper,
            'copper_change_count': len(changed_records), 'copper_changes': changed_records,
        }
    schematic_changes = []
    for identity in sorted(baseline.keys() | candidate.keys()):
        left, right = baseline.get(identity), candidate.get(identity)
        if not any(doc and doc['head']['docType'] in {'SCH', 'SCH_PAGE', 'SYMBOL'} for doc in (left, right)):
            continue
        old = left['records'] if left else {}
        new = right['records'] if right else {}
        changes = [{'type': key[0], 'id': key[1], 'before': simplify(old.get(key)), 'after': simplify(new.get(key))}
                   for key in sorted(old.keys() | new.keys()) if normalize(old.get(key)) != normalize(new.get(key))]
        if changes:
            schematic_changes.append({'document': identity, 'changes': changes})
    result['schematic_changes'] = schematic_changes
    return result


def panel(project, label, bounds, title, document=None):
    document = document if document is not None else boards(project).get(label)
    image = Image.new('RGB', (1200, 760), '#ffffff')
    draw = ImageDraw.Draw(image)
    draw.text((18, 10), title + ' — saved CAD, top-view projection; not a 3D clearance simulation', fill='black')
    if document is None:
        draw.text((18, 45), 'Board absent', fill='red')
        return image
    minimum_x, minimum_y, maximum_x, maximum_y = bounds
    scale = min(1100 / (maximum_x - minimum_x), 660 / (maximum_y - minimum_y))
    def point(horizontal, vertical):
        return (45 + (horizontal * MIL - minimum_x) * scale, 705 - (vertical * MIL - minimum_y) * scale)
    for value in records(document, 'POLY').values():
        if value.get('layerId') != 11:
            continue
        path = value.get('path', [])
        if len(path) < 2:
            continue
        coordinates = [point(path[0], path[1])]
        index = 2
        while index < len(path):
            if path[index] == 'L':
                index += 1
            elif path[index] == 'ARC':
                index += 2
            if index + 1 >= len(path) or not isinstance(path[index], (int, float)):
                break
            coordinates.append(point(path[index], path[index + 1]))
            index += 2
        if len(coordinates) > 1:
            draw.line(coordinates, fill='#1b7436', width=3)
    for value in records(document, 'LINE').values():
        draw.line([point(value['startX'], value['startY']), point(value['endX'], value['endY'])],
                  fill='#ba7373' if value['layerId'] == 1 else '#7d92bb', width=max(1, min(12, int(value['width'] * MIL * scale))))
    for name, component in components(document, project).items():
        center_x, center_y = component['x_mm'], component['y_mm']
        if not minimum_x - 5 <= center_x <= maximum_x + 5 or not minimum_y - 5 <= center_y <= maximum_y + 5:
            continue
        center = point(center_x / MIL, center_y / MIL)
        angle = math.radians(component['angle'])
        for pad in component['footprint_pads']:
            horizontal = pad['centerX']
            vertical = pad['centerY'] * (-1 if component['layer'] == 2 else 1)
            position = point(center_x / MIL + horizontal * math.cos(angle) - vertical * math.sin(angle),
                             center_y / MIL + horizontal * math.sin(angle) + vertical * math.cos(angle))
            shape = pad['defaultPad']
            if 'width' not in shape or 'height' not in shape:
                draw.ellipse((position[0]-2, position[1]-2, position[0]+2, position[1]+2), fill='#666666')
                continue
            radius_x = shape['width'] * MIL * scale / 2
            radius_y = shape['height'] * MIL * scale / 2
            color = '#a26d11' if pad.get('hole') else '#bb1818' if component['layer'] == 1 else '#253fbe'
            rectangle = (position[0]-radius_x, position[1]-radius_y, position[0]+radius_x, position[1]+radius_y)
            if pad['defaultPad']['padType'] == 'ELLIPSE':
                draw.ellipse(rectangle, outline=color, width=2)
            else:
                draw.rectangle(rectangle, outline=color, width=2)
            if name in {'J307', 'J207', 'J131'}:
                draw.text(position, str(pad['num']), fill='black')
        draw.ellipse((center[0]-3, center[1]-3, center[0]+3, center[1]+3), fill='black')
        draw.text(center, name + (' B' if component['layer'] == 2 else ' T'), fill='black')
    for value in records(document, 'PAD').values():
        if value.get('hole'):
            center = point(value['centerX'], value['centerY'])
            radius = value['hole']['width'] * MIL * scale / 2
            draw.ellipse((center[0]-radius, center[1]-radius, center[0]+radius, center[1]+radius), outline='black', width=2)
    draw.rectangle((0, 0, 1199, 32), fill='white')
    draw.text((18, 10), title + ' - saved CAD top-view; green outline; not a 3D clearance simulation', fill='black')
    draw.rectangle((0, 721, 1199, 759), fill='white')
    draw.text((20, 730), f'Window mm: {tuple(round(value, 3) for value in bounds)}; red top / blue bottom / brown drilled; custom pads show center only.', fill='black')
    return image


def render_comparison(baseline, candidate, output):
    paths = []
    for label in ('Arm', 'Hand'):
        before_components = components(boards(baseline)[label], baseline)
        name = 'J307' if label == 'Arm' else 'J207'
        center = before_components[name]
        after_board = boards(candidate).get(label)
        if after_board is None:
            before_identity = boards(baseline)[label]['head']['uuid']
            after_board = candidate.get(before_identity)
        after_components = components(after_board, candidate) if after_board else {}
        centers = [center] + [after_components[ref] for ref in (name, 'J131') if ref in after_components]
        bounds = (min(value['x_mm'] for value in centers) - 15, min(-2, min(value['y_mm'] for value in centers) - 8),
                  max(value['x_mm'] for value in centers) + 15, max(25, max(value['y_mm'] for value in centers) + 8))
        combined = Image.new('RGB', (1200, 1520), 'white')
        combined.paste(panel(baseline, label, bounds, label + ' BEFORE'), (0, 0))
        combined.paste(panel(candidate, label, bounds, label + ' AFTER', after_board), (0, 760))
        path = output / f'{label.lower()}-cad.png'
        combined.save(path)
        paths.append(path)
    return paths
