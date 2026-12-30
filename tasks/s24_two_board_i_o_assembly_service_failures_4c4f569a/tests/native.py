import hashlib
import json
import lzma
import math
import re
import subprocess
import zlib
from collections import Counter, defaultdict
from functools import lru_cache
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from PIL import Image, ImageDraw
from shapely import affinity
from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import unary_union
from shapely.strtree import STRtree

from native_records import UnsupportedNative, anomaly, decode_record, validated_rows
from placement import placement_candidates

MIL = 0.0254


class InvalidProject(ValueError):
    pass


class NativeDocuments(dict):
    def __init__(self):
        super().__init__()
        self.anomalies = []
        self.validated = False


def clean_documents(documents):
    if isinstance(documents, NativeDocuments) and documents.validated:
        return documents
    result = NativeDocuments()
    result.anomalies.extend(getattr(documents, 'anomalies', []))
    for identifier, rows in documents.items():
        head = next((value for kind, _, value in rows if kind == 'DOCHEAD' and isinstance(value, dict)), {})
        result[identifier] = validated_rows(rows, identifier, result.anomalies,
                                            head.get('docType'), identifier)
    result.validated = True
    return result


def not_measurable(group, search, **details):
    return {'status': 'not_measurable',
            'reason': f'not measurable on this board: {group}; searched {search}', **details}


def usable_bounds(shape):
    if shape is None or shape.is_empty:
        return None
    bounds = shape.bounds
    return bounds if len(bounds) == 4 and all(math.isfinite(value) for value in bounds) else None


def copper_stack(rows, measurements=None):
    declarations = {value['layerId']: value for kind, _, value in rows if kind == 'LAYER'}
    physical = {json.loads(identifier)[1]: value for kind, identifier, value in rows
                if kind == 'LAYER_PHYS'}
    enabled = [layer for layer, value in declarations.items()
               if value.get('use') and value['layerType'] in ('TOP', 'BOTTOM', 'SIGNAL', 'PLANE')]
    if not enabled:
        return [], declarations
    if any(layer not in physical or 'zIndex' not in physical[layer] for layer in enabled):
        if measurements is not None:
            measurements['copper_stack'] = not_measurable(
                'physical stack entries/order are absent for enabled copper layers',
                'native LAYER declarations matched to LAYER_PHYS zIndex entries',
                declared_enabled_layers=enabled)
        return [], declarations
    enabled.sort(key=lambda layer: physical[layer]['zIndex'])
    if len({physical[layer]['zIndex'] for layer in enabled}) != len(enabled):
        raise UnsupportedNative('Ambiguous native copper stack order', 'LAYER_PHYS.zIndex', physical)
    if declarations[enabled[0]]['layerType'] != 'TOP' or declarations[enabled[-1]]['layerType'] != 'BOTTOM':
        raise UnsupportedNative('Native copper stack has unsupported outer-layer ordering', 'LAYER.layerType', enabled)
    if any(declarations[layer]['layerType'] == 'PLANE' for layer in enabled):
        raise UnsupportedNative('Negative plane-layer topology requires native resolved copper inspection', 'LAYER.layerType', declarations)
    return enabled, declarations


def layer_span(layers, start, end):
    if start not in layers or end not in layers:
        raise UnsupportedNative('Copper span references an inactive or undeclared layer', 'layer_span', [start, end])
    first, last = sorted((layers.index(start), layers.index(end)))
    return layers[first:last + 1]


def via_span(value, rows, layers):
    if value.get('viaType', 'NORMAL') in ('NORMAL', 'SUTURE'):
        return layers
    if value.get('viaType') != 'BLIND':
        raise UnsupportedNative('Unsupported native via type', 'viaType', value.get('viaType'))
    matches = []
    for kind, identifier, rule in rows:
        if kind == 'RULE' and json.loads(identifier)[1] == 'BLIND':
            for entry in rule.get('ruleContext', {}).get('blinds', {}).get('content', []):
                if entry['name'] == value.get('ruleName'):
                    matches.append(layer_span(layers, entry['staLayerId'], entry['endLayerId']))
    if not matches:
        return []
    if any(span != matches[0] for span in matches):
        raise UnsupportedNative('Conflicting native blind/buried via rules', 'ruleName', value.get('ruleName'))
    return matches[0]


def load_project(path):
    documents = NativeDocuments()
    def record_error(identifier, property, raw, reason, current=None):
        documents.anomalies.append(anomaly(current or path.name, identifier,
                                           UnsupportedNative(reason, property, raw), current))
    try:
        with ZipFile(path) as archive:
            entries = [name for name in archive.namelist() if name.endswith(".epru")]
            for entry in entries:
                information = archive.getinfo(entry)
                if information.flag_bits & 1 or information.compress_type not in (0, 8, 12, 14):
                    record_error(entry, 'archive_member_encoding',
                                 {'encrypted': bool(information.flag_bits & 1), 'compression': information.compress_type},
                                 'Independent reader cannot decode this member; official-client validity not established')
                    continue
                with archive.open(entry) as stream:
                    current = None
                    for number, line in enumerate(stream, 1):
                        identifier = f'{entry}:line:{number}'
                        if b"||" not in line:
                            if line.strip():
                                record_error(identifier, 'stream_line', line.decode('utf-8', errors='replace'),
                                             'Uninterpreted non-record line; not proof the official client rejects this project', current)
                            continue
                        header, value = line.rstrip(b"\r\n").split(b"||", 1)
                        value = value.removesuffix(b"|")
                        if not value:
                            continue
                        try:
                            header, value = decode_record(header), decode_record(value)
                        except UnsupportedNative as error:
                            record_error(identifier, 'record_json', line.decode('utf-8', errors='replace'), str(error), current)
                            continue
                        if not isinstance(header, dict) or not isinstance(value, dict) or not isinstance(header.get('type'), str):
                            record_error(identifier, 'record', [header, value], 'Uninterpretable native record schema', current)
                            continue
                        kind = header['type']
                        if kind == 'DOCHEAD':
                            current = value.get('uuid') if isinstance(value.get('uuid'), str) else None
                            if current is not None:
                                documents.setdefault(current, [])
                        if current is None:
                            record_error(identifier, 'DOCHEAD.uuid', value, 'Record has no interpretable document header')
                            continue
                        documents[current].append((kind, header.get('id'), value))
    except (BadZipFile, zlib.error, lzma.LZMAError) as error:
        record_error(path.name, 'archive', None, f'Native archive cannot be interpreted: {error}; official-client validity not established')
    if not documents:
        record_error(path.name, 'documents', [], 'No native documents could be interpreted; official-client validity not established')
    return clean_documents(documents)


def attributes(rows):
    result = defaultdict(dict)
    for kind, identifier, value in rows:
        if kind == "ATTR":
            item = value.get('value')
            result[value.get("parentId") or ""][value["key"]] = str(item) if item is not None else None
    return result


def meta(rows):
    return next((value for kind, identifier, value in rows if kind == "META"), {})


def arc_points(start, end, degrees):
    delta_x, delta_y = end[0] - start[0], end[1] - start[1]
    angle = math.radians(degrees)
    if abs(angle) < 1e-10 or math.hypot(delta_x, delta_y) < 1e-8:
        return [start, end]
    center_x = (start[0] + end[0]) / 2 - delta_y / (2 * math.tan(angle / 2))
    center_y = (start[1] + end[1]) / 2 + delta_x / (2 * math.tan(angle / 2))
    radius = math.hypot(start[0] - center_x, start[1] - center_y)
    phase = math.atan2(start[1] - center_y, start[0] - center_x)
    count = max(2, math.ceil(abs(degrees) / 0.5))
    return [(center_x + radius * math.cos(phase + angle * step / count),
             center_y + radius * math.sin(phase + angle * step / count))
            for step in range(count + 1)]


def ring(path):
    if not path or len(path) < 2:
        return []
    if path[0] == "R":
        _, origin_x, origin_y, width, height, angle, *rest = path
        return list(affinity.rotate(box(origin_x, origin_y - height,
                                        origin_x + width, origin_y), angle,
                                    origin=(origin_x, origin_y)).exterior.coords)
    if path[0] == "CIRCLE":
        return list(Point(path[1], path[2]).buffer(path[3], 128).exterior.coords)
    points = [(path[0], path[1])]
    index = 2
    while index < len(path):
        operation = path[index]
        if operation == "L":
            index += 1
        elif operation in ("ARC", "CARC"):
            points.extend(arc_points(points[-1], (path[index + 2], path[index + 3]),
                                     path[index + 1])[1:])
            index += 4
            continue
        elif isinstance(operation, str):
            raise UnsupportedNative('Unsupported native geometry operation', 'path.operation', operation)
        if index < len(path):
            points.append((path[index], path[index + 1]))
            index += 2
    return points


def polygon(path):
    if not path:
        return Polygon()
    rings = path if isinstance(path[0], list) else [path]
    shape = Polygon()
    for contour in rings:
        points = ring(contour)
        if len(points) < 3:
            continue
        part = Polygon(points)
        part = part if part.is_valid else part.buffer(0)
        shape = shape.symmetric_difference(part)
    return shape


def remove_drilled_copper(copper, holes, bridges):
    trees = {layer: STRtree(shapes) for layer, shapes in holes.items()}
    result = []
    for layer, net, label, shape in copper:
        if layer in trees and label not in bridges:
            nearby = trees[layer].query(shape, predicate='intersects')
            if len(nearby):
                shape = shape.difference(unary_union([holes[layer][int(index)] for index in nearby]))
        result.append((layer, net, label, shape))
    return result


def pad_shape(pad, description=None):
    description = pad['defaultPad'] if description is None else description
    kind = description["padType"]
    if kind == "POLYGON":
        return polygon(description["path"])
    width, height = description["width"], description["height"]
    if width <= 0 or height <= 0:
        return Polygon()
    if width == 0 or height == 0:
        return Polygon()
    if kind == "ELLIPSE":
        shape = affinity.scale(Point(0, 0).buffer(1, 64), width / 2, height / 2)
    elif kind in ("RECT", "ROUNDRECT"):
        shape = box(-width / 2, -height / 2, width / 2, height / 2)
        radius = min(description.get('radius', 0), width / 2, height / 2)
        if radius > 0:
            shape = box(-width / 2 + radius, -height / 2 + radius,
                        width / 2 - radius, height / 2 - radius).buffer(radius, 64)
    elif kind == "OVAL":
        if height > width:
            axis = [(0, (width - height) / 2), (0, (height - width) / 2)]
        else:
            axis = [((height - width) / 2, 0), ((width - height) / 2, 0)]
        shape = LineString(axis).buffer(min(width, height) / 2, 64)
    else:
        raise UnsupportedNative('Unsupported native pad shape', 'defaultPad.padType', kind)
    return affinity.translate(affinity.rotate(shape, pad.get("padAngle", 0), origin=(0, 0)),
                              pad["centerX"], pad["centerY"])


def pad_hole(pad):
    hole = pad.get('hole')
    if not hole:
        return None
    kinds = {'ROUND': 'ELLIPSE', 'SLOT': 'OVAL', 'RECT': 'RECT'}
    if hole['holeType'] not in kinds:
        raise UnsupportedNative('Unsupported native hole shape', 'hole.holeType', hole['holeType'])
    shape = pad_shape({'centerX': pad.get('padOffsetX', 0), 'centerY': pad.get('padOffsetY', 0),
                       'padAngle': pad.get('relativeAngle', 0)},
                      {'padType': kinds[hole['holeType']], 'width': hole['width'], 'height': hole['height']})
    return affinity.translate(affinity.rotate(shape, pad.get('padAngle', 0), origin=(0, 0)),
                              pad['centerX'], pad['centerY'])


def placed_layer(layer, component, layers):
    replacements = component.get('layerIdReplacements') or {}
    layer = replacements.get(str(layer), replacements.get(layer, layer))
    if layers and component.get('layerId') == layers[-1] and layer in (layers[0], layers[-1]):
        return layers[-1] if layer == layers[0] else layers[0]
    return layer


def add_pad(copper, holes, bridges, pad_labels, pad, component, label, net, layers):
    if not layers:
        pad_labels.add(label)
        return
    if pad['layerId'] == 12:
        selected = layers
    else:
        selected = [placed_layer(pad['layerId'], component, layers)]
    if any(layer not in layers for layer in selected):
        raise UnsupportedNative('Pad is on an unsupported/inactive layer', 'layerId', pad['layerId'])
    descriptions = {layer: pad['defaultPad'] for layer in layers}
    for special in pad.get('specialPad') or []:
        for layer in layer_span(layers, special['startLayer'], special['endLayer']):
            descriptions[placed_layer(layer, component, layers)] = special['pad']
    hole = pad_hole(pad) if pad['layerId'] == 12 else None
    lands = [(layer, net, label, place(pad_shape(pad, descriptions[layer]), component)) for layer in selected]
    if hole is not None:
        hole = place(hole, component)
        for layer in layers:
            holes[layer].append(hole)
            if pad.get('plated'):
                copper.append((layer, net, label + ':barrel', hole.boundary))
        if pad.get('plated'):
            bridges.add(label + ':barrel')
    copper.extend(lands)
    pad_labels.add(label)


def conductor_shape(kind, value):
    if kind in ('LINE', 'ARC'):
        start, end = (value['startX'], value['startY']), (value['endX'], value['endY'])
        points = arc_points(start, end, value['angle']) if kind == 'ARC' else [start, end]
        return LineString(points).buffer(value['width'] / 2, 32)
    if kind == 'POLY':
        if value.get('polyType', 'NORMAL') != 'NORMAL':
            raise UnsupportedNative('Unsupported conductive polyline type', 'polyType', value.get('polyType'))
        points = ring(value['path'])
        return LineString(points).buffer(value['width'] / 2, 32) if len(points) >= 2 else Polygon()
    if kind in ('FILL', 'TEARDROP'):
        if value.get('fillStyle', 'SOLID') != 'SOLID':
            raise UnsupportedNative('Unsupported native fill style', 'fillStyle', value['fillStyle'])
        return polygon(value['path']).buffer(value.get('width', 0) / 2)
    raise UnsupportedNative('Unsupported native conductor', 'type', kind)


def place(shape, component):
    if component.get("layerId") == 2:
        shape = affinity.scale(shape, 1, -1, origin=(0, 0))
    return affinity.translate(affinity.rotate(shape, component.get("angle", 0), origin=(0, 0)),
                              component["x"], component["y"])


def board_title(documents, rows):
    board = meta(rows).get("board")
    identifier = next((value.get('uuid') for kind, _, value in rows if kind == 'DOCHEAD'), 'unnamed PCB')
    return meta(documents.get(board, [])).get("title", meta(rows).get("title", identifier))


def native_pin_names(documents, fields):
    symbol = documents.get(fields.get('Symbol'), [])
    names = attributes(symbol)
    return {str(names[identifier]['Pin Number']): names[identifier].get('Pin Name') or ''
            for kind, identifier, value in symbol if kind == 'PIN'
            and names[identifier].get('Pin Number') is not None}


def contact_domains(components, net_names):
    net_names = {net for net in net_names if net}
    contact = set()
    control = set()
    seeds = []
    branches = []
    bus = {net for net in net_names if re.search(r'CAN', net, re.I)}
    bus_seeds = []
    mount_terminals = set()
    contact_terminals = set()
    control_terminals = set()
    unresolved_devices = []
    connectivity = UnionFind()
    for net in net_names:
        if net:
            connectivity.root(net)
            if re.fullmatch(r'(?:GND\w*|VSS\w*|VCC\w*|VDD\w*|\+?\d+(?:[.V]\d+)?V?(?:_\w+)?)', net, re.I):
                control.add(net)
    for reference, component in components.items():
        pins = component['pins']
        nets = {net for net in pins.values() if net}
        properties = component['properties']
        description = json.dumps(properties, ensure_ascii=False).lower()
        relay = any(term in description for term in ('relay', '继电器', 'contact form', 'srd-05'))
        isolated = relay or any(term in description for term in ('opto', 'isolat', 'transformer', '光耦'))
        bridge = any(term in description for term in ('bridge rectifier', '整流桥'))
        pin_names = component.get('pin_names', {})
        mechanical = any(term in description for term in ('mounting', 'mount hole', 'screw', '安装孔', '螺丝'))
        if mechanical or 'SCREW' in reference.upper():
            mount_terminals.update(f'{reference}.{number}' for number in pins)
        for number, name in pin_names.items():
            if re.fullmatch(r'CAN[HL][0-9]*', re.sub(r'[^A-Z0-9]', '', name.upper())):
                terminal = f'{reference}.{number}'
                bus_seeds.append({'terminal': terminal, 'net': pins.get(number, ''),
                                  'basis': 'native CANH/CANL pin role'})
                if pins.get(number):
                    bus.add(pins[number])
        contacts = {number for number, name in pin_names.items()
                    if re.fullmatch(r'(?:COM(?:MON)?|N[OC])\d*', re.sub(r'[^A-Z0-9]', '', name.upper()))}
        coils = {number for number, name in pin_names.items()
                 if re.fullmatch(r'(?:COIL\d*|A[12])', re.sub(r'[^A-Z0-9]', '', name.upper()))}
        connector = reference.upper().startswith(('J', 'CN', 'TB')) or 'connector' in description
        if not (relay or connector):
            contacts = set()
        if relay and not contacts and 'srd-05' in description:
            contacts, coils = {'2', '3', '5'}, {'1', '4'}
        contact_terminals.update(f'{reference}.{number}' for number in contacts if number in pins)
        control_terminals.update(f'{reference}.{number}' for number in coils if number in pins)
        if not isolated and not connector and not bridge and len(pins) > 2:
            control_terminals.update(f'{reference}.{number}' for number in pins)
        for number, net in pins.items():
            if not net:
                continue
            if number in contacts or re.search(r'(?:RELAY|CONTACT|LOAD|OUTPUT).*[_-](?:COM|NO|NC)(?:\d+)?$', net, re.I):
                contact.add(net)
                seeds.append({'net': net, 'terminal': f'{reference}.{number}',
                              'basis': 'native contact pin/name or embedded original-device pinout'})
            if number in coils:
                control.add(net)
        if relay and not contacts and not any(net in contact for net in nets):
            unresolved_devices.append(reference)
        if not isolated and not connector and not bridge and len(pins) > 2:
            control.update(nets)
        if not isolated and not connector and (len(pins) == 2 or bridge):
            ordered = sorted(nets)
            for net in ordered[1:]:
                connectivity.join(ordered[0], net)
            if len(ordered) > 1:
                branches.append({'component': reference, 'nets': ordered,
                                 'basis': 'native two-terminal part' if len(pins) == 2 else 'native rectifier bridge'})
    groups = defaultdict(set)
    for net in connectivity.parents:
        groups[connectivity.root(net)].add(net)
    high = set(contact)
    uncertain = set()
    mixed = []
    for members in groups.values():
        high_anchors, low_anchors = members & contact, members & control
        if high_anchors and low_anchors:
            uncertain.update(members - contact - control)
            mixed.append({'nets': sorted(members), 'contact_anchors': sorted(high_anchors),
                          'control_anchors': sorted(low_anchors),
                          'components': [branch['component'] for branch in branches
                                         if members.intersection(branch['nets'])]})
        elif high_anchors:
            high.update(members)
    low = set(net_names) - high - uncertain
    low.update(control)
    return {'contact_nets': sorted(high), 'control_nets': sorted(low - {''}),
            'bus_nets': sorted(bus), 'bus_seeds': bus_seeds,
            'mount_terminals': sorted(mount_terminals),
            'contact_terminals': sorted(contact_terminals), 'control_terminals': sorted(control_terminals),
            'unresolved_nets': sorted(uncertain), 'contact_seeds': seeds,
            'suppression_branches': [branch for branch in branches if high.intersection(branch['nets'])],
            'mixed_domain_branches': mixed, 'unresolved_isolated_devices': unresolved_devices,
            'method': 'Native contact terminal semantics and embedded original-device fallback; '
                      'two-terminal/rectifier topology closure stops at control anchors. Mixed-domain '
                      'branches remain explicit, not reclassified as safe. No edge crosses a relay, '
                      'optoisolator or transformer. Confirm fitted populations and unknown pin roles '
                      'from the submitted circuit; this classification is evidence, not an insulation verdict.'}


def separation_measurements(copper, layers, domains, islands=()):
    copper = [(layer, net, label, piece) for layer, net, label, shape in copper
              for piece in (list(shape.geoms) if hasattr(shape, 'geoms') and not shape.is_empty else [shape])]
    high_nets = set(domains['contact_nets'])
    unresolved = set(domains['unresolved_nets'])
    low_nets = set(domains['control_nets'])
    bus_nets = set(domains.get('bus_nets', []))
    mounts = set(domains.get('mount_terminals', []))
    contacts = set(domains.get('contact_terminals', []))
    controls = set(domains.get('control_terminals', []))
    bus_terminals = {seed['terminal'] for seed in domains.get('bus_seeds', [])}
    selected = {group: set() for group in ('contact', 'control', 'mount', 'bus', 'unresolved')}
    for face, net, label, shape in copper:
        key = (face, label, shape.wkb)
        mounting = label.removesuffix(':barrel') in mounts or 'SCREW' in label.upper()
        terminal = label.removesuffix(':barrel')
        if net in high_nets or terminal in contacts:
            selected['contact'].add(key)
        if (net in low_nets or terminal in controls) and not mounting:
            selected['control'].add(key)
        if mounting:
            selected['mount'].add(key)
        if net in bus_nets or 'CAN' in (net or '').upper() or terminal in bus_terminals:
            selected['bus'].add(key)
        if net in unresolved:
            selected['unresolved'].add(key)
    for island in islands:
        members = set(island)
        for name, group in selected.items():
            if name != 'mount' and group.intersection(members):
                group.update(members)
    entries = {group: [entry for entry in copper if (entry[0], entry[2], entry[3].wkb) in members]
               for group, members in selected.items()}
    usable = {group: [entry for entry in members if usable_bounds(entry[3]) is not None]
              for group, members in entries.items()}
    search = ('native component pin roles and pad-net connectivity, contact/suppression topology, '
              'net-name aliases, all enabled copper layers, saved pours and physically connected '
              'unassigned copper (including plated layer bridges)')
    domains['copper_search'] = {
        'method': search, 'layers_searched': layers,
        'groups': {group: {'matched_shapes': len(entries[group]), 'usable_shapes': len(members),
                           'empty_shapes': len(entries[group]) - len(members),
                           'usable_layers': sorted({entry[0] for entry in members})}
                   for group, members in usable.items()}}
    separations = {}
    if not layers:
        separations['all_layers'] = not_measurable('enabled copper layer group is empty', search)
    for face in layers:
        high = [entry for entry in usable['contact'] if entry[0] == face]
        for group in ('control', 'mount', 'bus', 'unresolved'):
            low = [entry for entry in usable[group] if entry[0] == face]
            prefix = 'face' if face in (layers[0], layers[-1]) else 'layer'
            key = f'{prefix}{face}_contact_to_{group}'
            missing = [name for name, members in (('contact', high), (group, low)) if not members]
            if missing:
                separations[key] = not_measurable(
                    f'{", ".join(missing)} copper group empty on layer {face}', search,
                    missing_on_layer=missing,
                    missing_board_wide=[name for name in missing if not usable[name]],
                    usable_other_layers={name: sorted({entry[0] for entry in usable[name]}) for name in missing})
                continue
            if high and low:
                tree = STRtree([entry[3] for entry in low])
                nearest = []
                for entry in high:
                    neighbor = tree.nearest(entry[3])
                    if neighbor is None:
                        raise RuntimeError('separation_measurements: nonempty finite geometry has no spatial neighbor')
                    other = low[int(neighbor)]
                    nearest.append((entry[3].distance(other[3]) * MIL,
                                    f'{entry[1]}:{entry[2]}', f'{other[1]}:{other[2]}'))
                separations[key] = min(nearest)
    return separations


def inspect_board(documents, rows):
    documents = clean_documents(documents)
    anomalies = []
    rows = validated_rows(rows, 'PCB', anomalies, 'PCB')
    title = board_title(documents, rows)
    document = next((value.get('uuid') for kind, _, value in rows if kind == 'DOCHEAD'), None)
    for entry in anomalies:
        entry['board'] = title
    included_documents = set()

    def include_anomalies(identifier, reference=None):
        if identifier in included_documents:
            return
        included_documents.add(identifier)
        for entry in documents.anomalies:
            if entry['document'] == identifier:
                anomalies.append({**entry, 'board': title,
                                  'object': f"{reference}:{entry['object']}" if reference else entry['object']})

    include_anomalies(document)
    measurements = {}
    try:
        layers, layer_declarations = copper_stack(rows, measurements)
    except UnsupportedNative as error:
        anomalies.append(anomaly(title, 'copper_stack', error, document))
        layers, layer_declarations = [], {}
        measurements['copper_stack'] = not_measurable(str(error), 'native layer declarations and physical stack')
    if not layers:
        measurements.setdefault('copper_stack', not_measurable('enabled copper layers are absent', 'native LAYER declarations'))
    attrs = attributes(rows)
    pad_nets = {}
    for kind, identifier, value in rows:
        if kind == "PAD_NET":
            parts = json.loads(identifier)
            pad_nets[parts[1], parts[3]] = value.get("padNet") or ""
    components = {}
    copper = []
    holes = defaultdict(list)
    bridges = set()
    pad_labels = set()
    conductor_counts = Counter()
    object_classes = {}
    regions = []
    bodies = {}
    through_holes = {}
    outlines = []
    nets = defaultdict(lambda: {"length_mm": 0, "widths_mm": [], "vias": 0, "endpoints": []})
    pours = {identifier: value for kind, identifier, value in rows if kind == "POUR"}
    stack = []
    def process_record(kind, identifier, value):
        object_classes[identifier] = kind
        layer = value.get("layerId")
        if kind == "LAYER_PHYS":
            stack_layer = json.loads(identifier)[1]
            stack.append({"id": identifier, 'layer': stack_layer, 'enabled_copper': stack_layer in layers,
                          **{key: value[key] for key in
                          ("material", "thickness", "permittivity", 'zIndex') if key in value}})
        if kind == "POLY" and layer == 11:
            outlines.append(polygon(value["path"]))
            return
        if layer == 11 and kind in ('LINE', 'ARC', 'CIRCLE', 'ELLIPSE', 'RECT', 'FILL'):
            raise UnsupportedNative('Board contour requires an unsupported outline interpretation', 'outline.type', kind)
        if kind == "REGION":
            regions.append({"id": identifier, "layer": layer,
                            "prohibit": value.get("prohibitType", []),
                            "shape": polygon(value["path"])})
        if kind == "COMPONENT":
            local = attrs[identifier]
            device = meta(documents.get(local.get("Device"), [])).get("attributes", {})
            fields = {key: str(item) if item is not None else None for key, item in {**device, **local}.items()}
            designator = fields.get("Designator") or identifier
            for key in ('Footprint', 'Symbol', 'Device'):
                include_anomalies(fields.get(key), designator)
            footprint = validated_rows(documents.get(fields.get('Footprint'), []), title, anomalies,
                                       'FOOTPRINT', fields.get('Footprint'))
            if not footprint:
                measurements[f'footprint:{designator}'] = not_measurable(
                    f'embedded footprint for {designator} is absent', 'merged device/component Footprint UUID in native documents')
            pins = {}
            body_shapes = []
            for shape_kind, shape_id, shape_value in footprint:
                try:
                    if shape_kind == "POLY" and shape_value.get("layerId") == 48:
                        body_shapes.append(place(polygon(shape_value["path"]), value))
                    elif shape_value.get('layerId') == 48 and shape_kind in ('LINE', 'ARC', 'CIRCLE', 'ELLIPSE', 'RECT', 'FILL'):
                        raise UnsupportedNative('Nominal body contour requires an unsupported interpretation', 'body.type', shape_kind)
                    footprint_layer = placed_layer(shape_value.get('layerId'), value, layers)
                    if shape_kind != "PAD":
                        if footprint_layer in layers and shape_kind not in ('ATTR', 'LAYER', 'ACTIVE_LAYER'):
                            label = f'{designator}:{shape_id}'
                            copper.append((footprint_layer, shape_value.get('netName') or '', label,
                                           place(conductor_shape(shape_kind, shape_value), value)))
                            object_classes[label] = shape_kind
                            conductor_counts[f'{shape_kind}:layer{footprint_layer}'] += 1
                        elif layers and shape_kind in ('LINE', 'ARC', 'POLY', 'FILL', 'TEARDROP') and (
                                footprint_layer == 12 or footprint_layer in layer_declarations and
                                layer_declarations[footprint_layer]['layerType'] in ('TOP', 'BOTTOM', 'SIGNAL', 'PLANE')):
                            raise UnsupportedNative('Unsupported footprint copper layer', 'layerId', footprint_layer)
                        continue
                    number = str(shape_value["num"])
                    net = pad_nets.get((identifier, shape_id), "")
                    object_classes[f"{designator}.{number}"] = "PAD"
                    add_pad(copper, holes, bridges, pad_labels, shape_value, value,
                            f'{designator}.{number}', net, layers)
                    hole = pad_hole(shape_value) if shape_value['layerId'] == 12 else None
                    if hole is not None and not hole.is_empty:
                        through_holes[f'{designator}.{number}'] = {
                            'component': designator, 'shape': place(hole, value),
                            'plated': bool(shape_value.get('plated'))}
                    pins[number] = net
                    if net:
                        nets[net]["endpoints"].append(f"{designator}.{number}")
                except UnsupportedNative as error:
                    anomalies.append(anomaly(title, f'{designator}:{shape_id}', error, fields.get('Footprint')))
            if body_shapes:
                bodies[designator] = unary_union(body_shapes)
            components[designator] = {
                "id": identifier, "xy_mm": [value["x"] * MIL, value["y"] * MIL],
                "native_transform": {key: value[key] for key in
                                     ('x', 'y', 'angle', 'layerId', 'layerIdReplacements') if key in value},
                "angle": value.get("angle", 0), "layer": layer, "pins": pins,
                "mounting_side": layer_declarations.get(layer, {}).get('layerType')
                                 if layer_declarations.get(layer, {}).get('layerType') in ('TOP', 'BOTTOM')
                                 else 'unresolved',
                "pin_names": native_pin_names(documents, fields),
                "properties": {key: fields[key] for key in ("Name", "Value", "Manufacturer Part",
                    "Manufacturer", "Footprint", "DNP", "Add into BOM", "Datasheet", "Description", "Type", "Contact Form")
                    if fields.get(key) not in (None, "")}}
            return
        net = value.get("netName") or ""
        if not layers and kind in ('LINE', 'ARC', 'POLY', 'FILL', 'TEARDROP', 'VIA', 'POURED'):
            return
        if kind in ("LINE", "ARC") and layer in layers:
            start = (value["startX"], value["startY"])
            end = (value["endX"], value["endY"])
            points = arc_points(start, end, value["angle"]) if kind == "ARC" else [start, end]
            axis = LineString(points)
            nets[net]["length_mm"] += axis.length * MIL
            nets[net]["widths_mm"].append(value["width"] * MIL)
            copper.append((layer, net, identifier, axis.buffer(value["width"] / 2, 32)))
        elif kind == "PAD":
            label = f'pad:{identifier}'
            add_pad(copper, holes, bridges, pad_labels, value, {'x': 0, 'y': 0}, label, net, layers)
            nets[net]['endpoints'].append(label)
        elif kind == "VIA":
            shape = Point(value["centerX"], value["centerY"]).buffer(value["viaDiameter"] / 2, 64)
            hole = Point(value['centerX'], value['centerY']).buffer(value['holeDiameter'] / 2, 64)
            span = via_span(value, rows, layers)
            if not span:
                anomalies.append(anomaly(title, identifier, UnsupportedNative(
                    'Via span could not be resolved from the enabled stack and named native rules',
                    'ruleName', value.get('ruleName')), document))
                measurements[f'via_span:{identifier}'] = not_measurable(
                    f'via {identifier} copper span is unresolved',
                    'enabled copper layers and native BLIND rules matching ruleName; other copper remains inspectable')
                return
            hidden = value.get('unusedInnerLayers') or []
            if any(face not in span[1:-1] for face in hidden):
                raise UnsupportedNative('Removed via land lies outside the inner span', 'unusedInnerLayers', hidden)
            nets[net]['vias'] += 1
            for face in span:
                holes[face].append(hole)
                copper.append((face, net, identifier + ':barrel', hole.boundary))
                if face not in hidden:
                    copper.append((face, net, identifier, shape))
            bridges.add(identifier + ':barrel')
            object_classes[identifier + ':barrel'] = 'VIA'
        elif kind in ("FILL", "TEARDROP", 'POLY') and layer in layers:
            copper.append((layer, net, identifier, conductor_shape(kind, value)))
        elif kind == "POURED":
            source_id = json.loads(identifier)[1]
            if source_id not in pours:
                raise UnsupportedNative('Resolved copper has no interpretable source pour', 'POUR', source_id)
            source = pours[source_id]
            if source['layerId'] not in layers:
                raise UnsupportedNative('Saved copper pour is on an inactive/undeclared layer', 'POUR.layerId', source['layerId'])
            resolved = []
            for fill in value["pourFill"]:
                if fill.get('fill', True):
                    shape = polygon(fill['path'])
                else:
                    contours = fill['path']
                    contours = contours if contours and isinstance(contours[0], list) else [contours]
                    paths = [ring(path) for path in contours]
                    shape = unary_union([LineString(points) for points in paths if len(points) >= 2])
                if fill.get('strokeWidth'):
                    shape = shape.buffer(fill['strokeWidth'] / 2)
                shape = affinity.scale(shape, 10, 10, origin=(0, 0))
                resolved.append((source["layerId"], source.get("netName") or '', identifier, shape))
            copper.extend(resolved)
        elif layer in layers and kind not in ('LAYER', 'ACTIVE_LAYER', 'ATTR', 'REGION', 'POUR', 'SILK_OPTS'):
            raise UnsupportedNative('Unsupported object on enabled copper layer', 'type', kind)
        elif kind in ('PARTITION', 'PANEL', 'FPC', 'PLANE', 'PLANE_ZONE'):
            raise UnsupportedNative('Unsupported native conductor topology', 'type', kind)
        if kind in ('LINE', 'ARC', 'POLY', 'FILL', 'TEARDROP') and layer in layers:
            conductor_counts[f'{kind}:layer{layer}'] += 1
        elif layers and kind in ('LINE', 'ARC', 'POLY', 'FILL', 'TEARDROP') and (
                layer not in layer_declarations or layer_declarations[layer]['layerType'] in ('TOP', 'BOTTOM', 'SIGNAL', 'PLANE', 'MULTI')):
            raise UnsupportedNative('Conductor on inactive/undeclared copper layer', 'layerId', layer)
    for kind, identifier, value in rows:
        try:
            process_record(kind, identifier, value)
        except UnsupportedNative as error:
            anomalies.append(anomaly(title, identifier, error, document))
    saved_pours = {json.loads(identifier)[1] for kind, identifier, _ in rows if kind == 'POURED'}
    if set(pours) - saved_pours:
        measurements['unresolved_pours'] = not_measurable(
            'one or more saved resolved copper-fill groups are absent',
            'native POUR definitions matched to POURED records; boundaries are not substituted for resolved copper',
            pour_ids=sorted(set(pours) - saved_pours), other_copper_measurements='incomplete until pours are resolved')
    copper = remove_drilled_copper(copper, holes, bridges)
    outline = unary_union(outlines)
    bounds = usable_bounds(outline) if outline.area > 0 else None
    if bounds is None:
        measurements['outline'] = not_measurable('board outline is absent or has no physical area',
                                                 'all native POLY contours on board-outline layer 11')
    connector_offsets = {}
    for designator, component in components.items():
        body = bodies.get(designator)
        body_bounds = usable_bounds(body)
        component["body_bounds_mm"] = [coordinate * MIL for coordinate in body_bounds] if body_bounds else None
        component['through_hole_pads'] = {
            label: {'drill_bounds_mm': [coordinate * MIL for coordinate in hole['shape'].bounds],
                    'plated': hole['plated']}
            for label, hole in through_holes.items() if hole['component'] == designator}
        if body_bounds is None:
            component['body_measurement'] = not_measurable(
                f'{designator} nominal body group is absent or empty', 'embedded footprint layer-48 body contours')
        name = json.dumps(component["properties"]).lower()
        # Collect possible connectors for review. Neither pin count nor name
        # establishes an assembly interconnect for the automatic M1 test.
        if (len(component["pins"]) == 10 or re.fullmatch(r'J\d+', designator, re.I)
                or any(word in name for word in ('header', 'connector', 'board-to-board', 'inter-board'))):
            connector_offsets[designator] = None if body_bounds is None or bounds is None else abs(
                (body_bounds[1] + body_bounds[3] - bounds[1] - bounds[3]) * MIL / 2)
            if connector_offsets[designator] is None:
                measurements[f'connector_offset:{designator}'] = not_measurable(
                    'connector body or board outline group is empty', 'possible connector body and board-outline contours')
    for net, details in nets.items():
        widths = details.pop("widths_mm")
        details["minimum_width_mm"] = min(widths) if widths else None
        if not widths:
            details['width_measurement'] = not_measurable(
                f'LINE/ARC width group for net {net!r} is empty',
                'all enabled copper layers; pads, polygons and pours remain in physical connectivity/separation, '
                'but are not LINE/ARC track-width measurements')
        details["endpoints"] = sorted(set(details["endpoints"]))
    domains = contact_domains(components, {entry[1] for entry in copper})
    connectivity = physical_connectivity(copper, bridges, pad_labels, include_islands=True)
    separations = separation_measurements(copper, layers, domains, connectivity.pop('islands'))
    board = {"title": board_title(documents, rows),
             "uuid": next((value.get('uuid') for kind, _, value in rows if kind == 'DOCHEAD'), 'unnamed PCB'),
             "length_mm": (bounds[2] - bounds[0]) * MIL if bounds else None,
             "height_mm": (bounds[3] - bounds[1]) * MIL if bounds else None,
             "bounds_mil": list(bounds) if bounds else None, "connector_body_offsets_mm": connector_offsets,
             'measurement_status': measurements, 'anomalies': anomalies,
             'pad_drill_interpretation': 'Official-client import/export and Gerber experiment: a single-layer '
                                        'pad stays on its own copper layer; its stored hole field does not '
                                        'produce drilling or a plated barrel. Multilayer (layer 12) pad '
                                        'holes drill through the enabled copper stack. No span is guessed.',
             'reader_coverage': 'partial: omitted uninterpreted objects' if anomalies else 'interpreted',
             "components": components, "nets": dict(nets), "stack": stack,
             'placement_review': placement_candidates(components, bodies, through_holes),
             'enabled_copper_layers_top_to_bottom': layers,
             'copper_coverage': {'native_conductor_counts': dict(sorted(conductor_counts.items())),
                                 'modeled_shapes_by_layer': dict(sorted(Counter(entry[0] for entry in copper).items())),
                                 'plated_barrel_count': len(bridges), 'saved_pours': len(saved_pours)},
             "contact_domain": domains, "separations_mm": separations,
             "physical_connectivity": connectivity,
             "regions": [{"id": region["id"], "layer": region["layer"], "prohibit": region["prohibit"],
                          "bounds_mm": [coordinate * MIL for coordinate in region["shape"].bounds]
                          if usable_bounds(region['shape']) is not None else None,
                          "area_mm2": region["shape"].area * MIL * MIL,
                          'measurement': {'status': 'measured'} if region['shape'].area > 0 else not_measurable(
                              f'region {region["id"]} geometry is empty', 'native REGION contours')}
                         for region in regions]}
    return board, {"outline": outline, "regions": regions, "copper": copper, "bodies": bodies,
                   "object_classes": object_classes, 'through_holes': through_holes}


class UnionFind:
    def __init__(self):
        self.parents = {}

    def root(self, value):
        self.parents.setdefault(value, value)
        root = value
        while self.parents[root] != root:
            root = self.parents[root]
        while self.parents[value] != value:
            parent = self.parents[value]
            self.parents[value] = root
            value = parent
        return root

    def join(self, first, second):
        self.parents[self.root(first)] = self.root(second)


def physical_connectivity(copper, bridges=(), pad_labels=(), include_islands=False):
    entries = []
    empty_pads = {}
    present_pads = set()
    for layer, net, label, shape in copper:
        pieces = list(shape.geoms) if hasattr(shape, 'geoms') else [shape]
        entries.extend((layer, net, label, piece) for piece in pieces if not piece.is_empty)
        if label in pad_labels:
            if shape.is_empty:
                empty_pads[label] = (layer, net, label, shape)
            else:
                present_pads.add(label)
    entries.extend(entry for label, entry in empty_pads.items() if label not in present_pads)
    union = UnionFind()
    by_layer = defaultdict(list)
    labels = defaultdict(list)
    for index, entry in enumerate(entries):
        union.root(index)
        by_layer[entry[0]].append(index)
        labels[entry[2]].append(index)
    for indices in by_layer.values():
        tree = STRtree([entries[index][3] for index in indices])
        for index in indices:
            for neighbor in tree.query(entries[index][3].buffer(1e-5), predicate='intersects'):
                union.join(index, indices[int(neighbor)])
    for label in bridges:
        positions = labels[label]
        for position in positions[1:]:
            union.join(positions[0], position)
    pad_groups = defaultdict(lambda: defaultdict(set))
    island_nets = defaultdict(set)
    island_objects = defaultdict(set)
    islands = defaultdict(set)
    for index, (layer, net, label, shape) in enumerate(entries):
        root = union.root(index)
        if include_islands:
            islands[root].add((layer, label, shape.wkb))
        if net:
            island_nets[root].add(net)
            island_objects[root].add((layer, label))
        if net and label in pad_labels:
            pad_groups[net][root].add(label)
    disconnected = {net: sorted(sorted(group) for group in groups.values())
                    for net, groups in sorted(pad_groups.items()) if len(groups) > 1}
    shorts = [{'nets': sorted(nets), 'objects': sorted(island_objects[root])[:12],
               'object_count': len(island_objects[root])}
              for root, nets in island_nets.items() if len(nets) > 1]
    absent_pads = set(pad_labels) - present_pads
    measurements = {}
    if not any(not entry[3].is_empty for entry in entries):
        measurements['copper'] = not_measurable('all conductive geometry groups are empty',
                                               'all enabled layers, native tracks, fills, resolved pours, pads and barrels')
    if not pad_labels:
        measurements['pad_connectivity'] = not_measurable('native pad terminal group is empty',
                                                         'board pads and all embedded component footprints')
    elif absent_pads:
        measurements['pad_connectivity'] = not_measurable('one or more pad terminals have no usable copper',
            'all enabled layers after drill subtraction', terminals=sorted(absent_pads))
    result = {'method': 'All enabled copper layers; same-layer intersections including unassigned copper; '
                      'only explicit plated barrels bridge their declared spans; holes removed; '
                      '0.00001 mil numerical tolerance. Nominal geometry, not fabrication DRC.',
            'measurement_status': measurements,
            'disconnected_pad_nets': disconnected, 'shorted_net_groups': shorts}
    if include_islands:
        result['islands'] = list(islands.values())
    return result


def schematic_vertex_index(vertices):
    points = []
    buckets = defaultdict(list)
    for x_coord, y_coord, node in vertices:
        cell_x, cell_y = math.floor(x_coord / 0.25), math.floor(y_coord / 0.25)
        nearby = [index for delta_x in (-1, 0, 1) for delta_y in (-1, 0, 1)
                  for index in buckets[cell_x + delta_x, cell_y + delta_y]
                  if abs(points[index][0] - x_coord) <= 0.25
                  and abs(points[index][1] - y_coord) <= 0.25]
        if not nearby:
            buckets[cell_x, cell_y].append(len(points))
            points.append((x_coord, y_coord, node))
    return points, STRtree([box(x_coord - 0.25, y_coord - 0.25,
                               x_coord + 0.25, y_coord + 0.25)
                           for x_coord, y_coord, _ in points])


@lru_cache(maxsize=256)
def ordered_symbol_parts(parts):
    if len(parts) < 2:
        return tuple(identifier for identifier, _ in parts)
    script = '''
const parts = JSON.parse(require('fs').readFileSync(0, 'utf8'));
parts.sort((first, second) => {
    const firstParts = first[1].split('.'), secondParts = second[1].split('.');
    for (let index = 0; index < Math.max(firstParts.length, secondParts.length); index++) {
        if (firstParts[index] && secondParts[index]) {
            const firstNumber = Number(firstParts[index]), secondNumber = Number(secondParts[index]);
            const order = !isNaN(firstNumber) && !isNaN(secondNumber)
                ? (firstNumber > secondNumber ? 1 : firstNumber === secondNumber ? 0 : -1)
                : firstParts[index].localeCompare(secondParts[index]);
            if (order) return order;
        } else return firstParts.length > secondParts.length ? 1 : -1;
    }
    return 0;
});
process.stdout.write(JSON.stringify(parts.map(part => part[0])));
'''
    result = subprocess.run(['node', '-e', script], input=json.dumps(parts), check=True,
                            capture_output=True, text=True, timeout=10)
    return tuple(json.loads(result.stdout))


def resolve_symbol_part(symbol, requested):
    parts = {identifier: value.get('title', '') for kind, identifier, value in symbol if kind == 'PART'}
    if not parts:
        return requested
    populated = {value.get('partId') for kind, _, value in symbol
                 if kind not in ('DOCHEAD', 'HEAD', 'PART', 'ATTR') and value.get('partId') in parts}
    selected = requested if requested in parts else None
    if selected is not None and (selected in populated or not populated):
        return selected
    ordered = ordered_symbol_parts(tuple(parts.items()))
    return next((part for part in ordered if part in populated), ordered[0])


def schematic_summary(documents, rows):
    documents = clean_documents(documents)
    anomalies = []
    rows = validated_rows(rows, 'schematic', anomalies, 'SCH_PAGE')
    attrs = attributes(rows)
    union = UnionFind()
    terminals = {}
    labels = defaultdict(list)
    wire_lines = defaultdict(list)
    wire_vertices = []
    component_data = {}
    part_resolutions = []
    for kind, identifier, value in rows:
        if kind == "LINE" and value.get("lineGroup"):
            wire_lines[value["lineGroup"]].append(value)
    for kind, identifier, value in rows:
        if kind != "WIRE":
            continue
        node = ("wire", identifier)
        union.root(node)
        for line in wire_lines[identifier]:
            for end in ("start", "end"):
                wire_vertices.append((line[f"{end}X"], line[f"{end}Y"], node))
        for key in ("NET", "Net Name", "Name"):
            if attrs[identifier].get(key):
                labels[attrs[identifier][key]].append(node)
    wire_vertices, vertex_tree = schematic_vertex_index(wire_vertices)
    for kind, identifier, value in rows:
        if kind != "COMPONENT":
            continue
        fields = attrs[identifier]
        symbol = documents.get(fields.get("Symbol"), [])
        symbol_attrs = attributes(symbol)
        reference = fields.get("Designator")
        part_id = resolve_symbol_part(symbol, value.get('partId'))
        if part_id != value.get('partId'):
            part_resolutions.append({'reference': reference, 'component': identifier,
                                     'symbol': fields.get('Symbol'), 'requested': value.get('partId'),
                                     'resolved': part_id})
        if reference:
            component_data[reference] = {key: fields[key] for key in
                ("Name", "Value", "Manufacturer Part", "Device", "Symbol") if key in fields}
        angle = math.radians(-value.get("rotation", 0))
        for pin_kind, pin_id, pin in symbol:
            if pin_kind != "PIN" or pin.get("partId") != part_id:
                continue
            local_x, local_y = pin["x"], pin["y"]
            if value.get("isMirror"):
                local_x = -local_x
            position = (value["x"] + local_x * math.cos(angle) - local_y * math.sin(angle),
                        value["y"] + local_x * math.sin(angle) + local_y * math.cos(angle))
            matches = vertex_tree.query(Point(position))
            node = wire_vertices[min(matches)][2] if len(matches) else ("pin", identifier, pin_id)
            union.root(node)
            number = symbol_attrs[pin_id].get("Pin Number")
            if reference and number is not None:
                terminals[f"{reference}.{number}"] = node
            for key in ("Global Net Name", "Net Name"):
                if fields.get(key) and len(matches):
                    labels[fields[key]].append(node)
    for positions in labels.values():
        for position in positions[1:]:
            union.join(positions[0], position)
    groups = defaultdict(list)
    names = defaultdict(list)
    for terminal, position in terminals.items():
        groups[union.root(position)].append(terminal)
    for name, positions in labels.items():
        for position in positions:
            names[union.root(position)].append(name)
    return {"uuid": next((value['uuid'] for kind, _, value in rows if kind == 'DOCHEAD'), 'unknown sheet'),
            "schematic": meta(rows).get("schematic"), 'anomalies': anomalies,
            "title": meta(rows).get("title"), "components": component_data,
            "part_resolutions": part_resolutions,
            "part_resolution_method": "Use the requested symbol PART when present; otherwise the "
                                      "first part in dotted-title order. Empty parts fall back to "
                                      "the first populated part, as in the native client. Never union parts.",
            "connectivity_method": "Native WIRE/lineGroup identity and named nets; pins attach to "
                                   "wire vertices within 0.25 schematic units per axis, selecting "
                                   "the first wire at a shared vertex. Segment interiors and "
                                   "geometric crossings do not merge native wire groups.",
            "nets": [{"names": sorted(set(names[key])), "terminals": sorted(members)}
                     for key, members in groups.items()], "pin_count": len(terminals)}


def compare_schematic(board, sheets):
    pcb_members = {}
    for net, details in board["nets"].items():
        if net:
            members = frozenset(details["endpoints"])
            for terminal in members:
                pcb_members[terminal] = members
    schematic_members = {}
    connectivity = UnionFind()
    named = {}
    for sheet in sheets:
        for entry in sheet["nets"]:
            members = entry["terminals"]
            if not members:
                continue
            for terminal in members:
                connectivity.join(members[0], terminal)
            for name in entry["names"]:
                if name in named:
                    connectivity.join(named[name], members[0])
                named[name] = members[0]
    groups = defaultdict(set)
    for terminal in connectivity.parents:
        groups[connectivity.root(terminal)].add(terminal)
    for members in groups.values():
        for terminal in members:
            schematic_members[terminal] = frozenset(members)
    discrepancies = []
    for terminal in sorted(set(pcb_members) | set(schematic_members)):
        pcb = pcb_members.get(terminal, frozenset((terminal,)))
        schematic = schematic_members.get(terminal, frozenset((terminal,)))
        if pcb != schematic:
            discrepancies.append({"pin": terminal, "pcb_peers": sorted(pcb), "sch_peers": sorted(schematic)})
    measurements = {}
    if not schematic_members:
        measurements['schematic'] = not_measurable('schematic terminal group is empty',
                                                  'all native sheets associated with this board, pin roles and wire connectivity')
    if not pcb_members:
        measurements['pcb'] = not_measurable('PCB assigned-net terminal group is empty',
                                            'all native PAD_NET records and embedded component pads')
    return {'measurement_status': measurements, "schematic_pins": len(schematic_members),
            "pcb_pins": sum(len(component["pins"]) for component in board["components"].values()),
            "pcb_pins_with_assigned_net": len(pcb_members),
            "discrepancy_count": len(discrepancies), "discrepancies": discrepancies[:60]}


def compare_regions(original, candidate, original_geometry, candidate_geometry):
    original_bounds = usable_bounds(original_geometry["outline"])
    candidate_bounds = usable_bounds(candidate_geometry["outline"])
    if original_bounds is None:
        raise RuntimeError(f'compare_regions [{original["title"]}]: evaluator baseline outline is empty')
    shift_x = 0
    shift_y = (candidate_bounds[1] + candidate_bounds[3] - original_bounds[1] - original_bounds[3]) / 2 if candidate_bounds else None
    results = []
    for region in original_geometry["regions"]:
        target = region["shape"].intersection(original_geometry["outline"])
        if target.is_empty or target.area <= 0:
            results.append({'original_id': region['id'], **not_measurable(
                'protected region has no area inside the original outline', 'original REGION contours clipped to original board')})
            continue
        covering = [entry["shape"] for entry in candidate_geometry["regions"]
                    if entry["layer"] == region["layer"] and
                    set(region["prohibit"]).issubset(entry["prohibit"])]
        covered = unary_union(covering)
        uncovered = target.difference(covered).area * MIL * MIL
        centered_uncovered = affinity.translate(target, shift_x, shift_y).difference(covered).area * MIL * MIL if shift_y is not None else None
        intrusions = []
        if "COMPONENT" in region["prohibit"]:
            for reference, body in candidate_geometry["bodies"].items():
                overlap = target.intersection(body).area * MIL * MIL
                if overlap > 1e-6:
                    intrusions.append([reference, overlap])
        for face, net, identifier, shape in candidate_geometry["copper"]:
            object_class = candidate_geometry["object_classes"].get(identifier)
            blocked = (("COPPER" in region["prohibit"] and object_class == "POURED") or
                       ("TRACK" in region["prohibit"] and object_class in ("LINE", "ARC", "VIA")) or
                       ("FILL" in region["prohibit"] and object_class == "FILL"))
            if face == region["layer"] and blocked:
                overlap = target.intersection(shape).area * MIL * MIL
                if overlap > 1e-6:
                    intrusions.append([identifier, overlap])
        results.append({"original_id": region["id"], "layer": region["layer"],
                        "prohibit": region["prohibit"], "uncovered_common_datum_mm2": uncovered,
                        "uncovered_transverse_center_datum_mm2": centered_uncovered,
                        "geometric_intersections_requiring_population_review": intrusions[:30]})
    measurements = {}
    if candidate_bounds is None:
        measurements['transverse_registration'] = not_measurable('candidate outline group is empty', 'native layer-11 contours')
    if not original_geometry['regions']:
        measurements['protected_regions'] = not_measurable('original protected-region group is empty', 'all original native REGION records')
    return {'measurement_status': measurements,
            "registration": "common CAD datum and unchanged-height transverse center; original regions clipped to original board. Board length growth is not a datum translation. Alternate global movement requires submitted mechanical evidence.",
            "translation_mil": [shift_x, shift_y], "original_regions": results}


def render_board(board, geometry, destination):
    bounds = usable_bounds(geometry['outline'])
    if bounds is None:
        bounds = usable_bounds(unary_union([entry[3] for entry in geometry['copper']] + list(geometry['bodies'].values())))
    min_x, min_y, max_x, max_y = bounds or (0, 0, 1, 1)
    scale = min(990 / max(max_x - min_x, 1), 940 / max(max_y - min_y, 1))
    image = Image.new("RGB", (2200, 1200), "white")
    draw = ImageDraw.Draw(image)
    panel_left = 0

    def coordinates(points):
        return [(panel_left + 50 + (point[0] - min_x) * scale,
                 1100 - (point[1] - min_y) * scale) for point in points]

    def draw_shape(shape, fill):
        if shape.is_empty:
            return
        if shape.geom_type == "Polygon":
            exterior = coordinates(shape.exterior.coords)
            left = max(0, math.floor(min(point[0] for point in exterior)))
            top = max(0, math.floor(min(point[1] for point in exterior)))
            right = min(image.width, math.ceil(max(point[0] for point in exterior)) + 1)
            bottom = min(image.height, math.ceil(max(point[1] for point in exterior)) + 1)
            if right <= left or bottom <= top:
                return
            mask = Image.new('1', (right - left, bottom - top), 0)
            mask_draw = ImageDraw.Draw(mask)
            mask_draw.polygon([(point[0] - left, point[1] - top) for point in exterior], fill=1)
            for hole in shape.interiors:
                mask_draw.polygon([(point[0] - left, point[1] - top)
                                   for point in coordinates(hole.coords)], fill=0)
            image.paste(fill, (left, top), mask)
        elif hasattr(shape, "geoms"):
            for child in shape.geoms:
                draw_shape(child, fill)

    def draw_boundary(shape, color, width=2):
        if shape.is_empty:
            return
        if shape.geom_type == 'Polygon':
            draw.line(coordinates(shape.exterior.coords), fill=color, width=width)
            for ring in shape.interiors:
                draw.line(coordinates(ring.coords), fill=color, width=width)
        elif hasattr(shape, 'geoms'):
            for child in shape.geoms:
                draw_boundary(child, color, width)

    draw.text((30, 20), f'{board["title"]}: separate mounting faces; enabled copper layers {board["enabled_copper_layers_top_to_bottom"]}', fill="black")
    draw.text((30, 40), 'Both panels use top-view XY coordinates; BOTTOM is not mirrored. Internal copper is in the native audit.', fill='black')
    draw.text((30, 60), 'Green/blue: nominal bodies on that face. Orange: unknown side (shown in both). Black dots: component drills, not lead heights.', fill='black')
    draw.text((30, 80), 'Magenta: native region contours; restrictions/layer IDs are in the audit. Fitted/DNP alternatives require submitted assembly evidence.', fill='black')
    if usable_bounds(geometry['outline']) is None:
        draw.text((30, 100), 'Outline not measurable: view uses remaining geometry only.', fill='black')
    layers = board['enabled_copper_layers_top_to_bottom']
    for position, side in enumerate(('TOP', 'BOTTOM')):
        panel_left = position * 1100
        face = layers[0 if side == 'TOP' else -1] if layers else None
        draw.text((panel_left + 30, 125), f'{side} — native outer copper layer {face}; bodies labelled by mounting side', fill='black')
        for layer, net, identifier, shape in geometry['copper']:
            if layer == face:
                draw_shape(shape, '#f0caca' if side == 'TOP' else '#c7d9ee')
        for hole in geometry.get('through_holes', {}).values():
            draw_shape(hole['shape'], '#303030')
        for reference, body in sorted(geometry['bodies'].items()):
            component = board['components'][reference]
            mounting_side = component.get('mounting_side', 'unresolved')
            if usable_bounds(body) is None or mounting_side in ('TOP', 'BOTTOM') and mounting_side != side:
                continue
            color = '#075920' if mounting_side == 'TOP' else '#174eb0' if mounting_side == 'BOTTOM' else '#bc6200'
            draw_boundary(body, color)
            point = coordinates([body.centroid.coords[0]])[0]
            draw.text(point, f'{reference} [{mounting_side}]', fill=color)
        for region in geometry['regions']:
            draw_boundary(region['shape'], '#8e22a0', 2)
        draw_boundary(geometry['outline'], 'black', 3)
    draw.line([(1100, 115), (1100, 1180)], fill='#999999', width=2)
    image.save(destination)


def render_target_boards(original, revised, geometry, correspondence, render_directory):
    render_directory.mkdir(parents=True, exist_ok=True)
    by_uuid = {board['uuid']: board for board in revised['boards']}
    selected = [(match, by_uuid[match['candidate_board_uuid']])
                for match in correspondence if match['status'] == 'matched']
    used = {board['uuid'] for match, board in selected}
    unassigned = [board for board in revised['boards'] if board['uuid'] not in used and
                  (board['components'] or usable_bounds(geometry[board['uuid']]['outline']) is not None)]
    if len(unassigned) <= len(original['boards']) - len(selected):
        selected.extend((None, board) for board in unassigned)
    images = []
    for index, (match, board) in enumerate(selected):
        destination = render_directory / f'board-{index + 1}.png'
        render_board(board, geometry[board['uuid']], destination)
        images.append({
            'source_board_uuid': match['source_board_uuid'] if match else None,
            'source_board_title': match['source_board_title'] if match else None,
            'candidate_board_uuid': board['uuid'], 'candidate_board_title': board['title'],
            'correspondence_status': 'matched' if match else 'unestablished: inspect this submitted layout directly',
            'views': 'TOP and BOTTOM mounting faces in separate panels, common top-view XY datum; '
                     'unknown-side bodies explicitly labelled; component drills on both faces',
            'image': destination.name, 'sha256': hashlib.sha256(destination.read_bytes()).hexdigest(),
        })
    rendered = {entry['candidate_board_uuid'] for entry in images}
    return {
        'source_project_sha256': original.get('sha256'), 'candidate_project_sha256': revised.get('sha256'),
        'selection_rule': 'One-to-one original assembly correspondence by native PCB, assembly and schematic '
                          'identity, retained component identities and pin signatures, then title. '
                          'Ordering and component count do not choose layouts. Unresolved correspondence '
                          'is not proof of a missing board. Unassigned nonempty layouts fill remaining '
                          'slots only when all fit; never substitute blank auxiliaries.',
        'correspondence': correspondence, 'images': images,
        'unrendered_candidate_boards': [{'uuid': board['uuid'], 'title': board['title']}
                                       for board in revised['boards'] if board['uuid'] not in rendered],
    }


def inspect_project(path):
    documents = load_project(path)
    def document_type(rows):
        return next((value['docType'] for kind, _, value in rows if kind == 'DOCHEAD'), None)
    counts = Counter(document_type(rows) for rows in documents.values())
    sheets = [schematic_summary(documents, rows) for rows in documents.values()
              if document_type(rows) == "SCH_PAGE"]
    boards = []
    geometry = {}
    invalid_boards = []
    for rows in documents.values():
        if document_type(rows) != "PCB":
            continue
        board, shapes = inspect_board(documents, rows)
        board_uuid = meta(rows).get("board")
        board['assembly_uuid'] = board_uuid
        schematics = {identifier for identifier, entries in documents.items()
                      if document_type(entries) == "SCH" and meta(entries).get("board") == board_uuid}
        selected_sheets = [sheet for sheet in sheets if sheet["schematic"] in schematics]
        board["schematic_comparison"] = compare_schematic(board, selected_sheets)
        associated = {sheet['uuid'] for sheet in selected_sheets}
        associated.update(fields.get('Symbol') for sheet in selected_sheets
                          for fields in sheet['components'].values())
        board['anomalies'].extend({**entry, 'board': board['title']}
                                  for entry in documents.anomalies if entry['document'] in associated)
        if board['anomalies']:
            board['reader_coverage'] = 'partial: omitted uninterpreted objects'
            board['schematic_comparison']['reader_coverage'] = 'partial; omissions are not established circuit discrepancies'
            board['physical_connectivity']['reader_coverage'] = 'partial; omitted copper cannot establish opens or safe clearances'
        board["schematics"] = selected_sheets
        boards.append(board)
        geometry[board["uuid"]] = shapes
    boards.sort(key=lambda board: board['uuid'])
    return {"project": path.name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "document_counts": dict(counts), "boards": boards, "invalid_boards": invalid_boards,
            'anomalies': documents.anomalies,
            'official_client_validity': 'not inferred from independent-reader coverage',
            "schematics_without_inspectable_layout": [sheet for sheet in sheets if not any(
                sheet["uuid"] == attached["uuid"] for board in boards for attached in board["schematics"])]}, geometry
