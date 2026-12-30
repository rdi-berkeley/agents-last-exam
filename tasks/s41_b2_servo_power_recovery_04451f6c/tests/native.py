import collections
import hashlib
import json
import math
from pathlib import Path
from zipfile import BadZipFile, ZipFile


class InvalidNative(ValueError):
    pass


def pad_hole(body, source='pad'):
    hole = body.get('hole')
    if hole is None:
        return None
    if not isinstance(hole, dict):
        raise InvalidNative(f'{source}: hole must be a native hole definition or null')
    dimensions = [hole.get('width'), hole.get('height')]
    if any(type(value) not in (int, float) or not math.isfinite(value) or value < 0 for value in dimensions):
        raise InvalidNative(f'{source}: hole dimensions must be finite nonnegative numbers; got {dimensions!r}')
    if dimensions == [0, 0]:
        return None
    if min(dimensions) == 0:
        raise InvalidNative(f'{source}: a drilled hole needs two positive dimensions; only 0/0 denotes no hole; got {dimensions!r}')
    return hole


def digest(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def comparison_fingerprint(native):
    value = {
        'parts': {reference: {key: part['attributes'].get(key, '') for key in ('Value', 'Manufacturer Part')}
                  for reference, part in native['parts'].items()},
        'pins': native['pcb_pins'],
        'schematic_pins': native['schematic_pins'],
        'pads': sorted((pad['terminal'], pad['net'], tuple(round(coordinate, 4) for coordinate in pad['center']), pad['layer'],
                        json.dumps(pad['shape']['defaultPad'], sort_keys=True), json.dumps(pad_hole(pad['shape'], pad['terminal']), sort_keys=True)) for pad in native['pads']),
        'traces': sorted((trace['net'], trace['layer'], trace['width_mm'], tuple(tuple(round(coordinate, 4) for coordinate in point) for point in trace['points'])) for trace in native['traces']),
        'outline': native['summary'].get('outline_extents_mm'),
    }
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def documents(path):
    documents_by_uuid = {}
    try:
        with ZipFile(path) as archive:
            names = [name for name in archive.namelist() if name.endswith('.epru')]
            if not names:
                raise InvalidNative('No native project log in the epro2 archive')
            for name in names:
                current = None
                with archive.open(name) as stream:
                    for raw in stream:
                        line = raw.decode('utf-8-sig').strip()
                        if not line:
                            continue
                        header_text, body_text = line.split('||', 1)
                        header = json.loads(header_text)
                        body_text = body_text.removesuffix('|')
                        body = json.loads(body_text) if body_text else None
                        if header['type'] in ('DOCHEAD', 'DOCTYPE'):
                            current = documents_by_uuid.setdefault(body['uuid'], {'head': body, 'records': {}})
                        if current is None:
                            raise InvalidNative('Native records precede document header')
                        key = (header['type'], str(header.get('id', header['type'])))
                        previous = current['records'].get(key)
                        if previous is None or header.get('ticket', 0) >= previous[0].get('ticket', 0):
                            current['records'][key] = (header, body)
    except (BadZipFile, UnicodeDecodeError, json.JSONDecodeError, KeyError, ValueError) as error:
        raise InvalidNative(f'Unreadable native archive: {error}') from error
    result = {}
    for uuid, document in documents_by_uuid.items():
        rows = [(header, body) for header, body in document['records'].values() if isinstance(body, dict)]
        if not any(header['type'] == 'DELETE_DOC' for header, body in rows):
            result[uuid] = rows
    return result


def records(rows, kind):
    return [(header, body) for header, body in rows if header['type'] == kind]


def attributes(rows):
    values = collections.defaultdict(dict)
    for header, body in records(rows, 'ATTR'):
        values[body.get('parentId', '')][body['key']] = body.get('value')
    return values


def metadata(rows):
    return next((body for header, body in records(rows, 'META')), {})


def components(rows, docs):
    attrs = attributes(rows)
    output = {}
    for header, body in records(rows, 'COMPONENT'):
        explicit = {**body.get('attrs', {}), **attrs[header['id']]}
        device = docs.get(explicit.get('Device'), [])
        merged = {**metadata(device).get('attributes', {}), **explicit}
        designator = merged.get('Designator')
        if designator and '?' not in designator and merged.get('Convert to PCB', 'yes') != 'no':
            output[header['id']] = {'ref': designator, 'attributes': merged, 'placement': body}
    return output


def transformed(horizontal, vertical, placement, schematic=False):
    if not schematic and placement.get('layerId') == 2:
        vertical = -vertical
    angle = math.radians(placement.get('rotation' if schematic else 'angle', 0))
    if schematic:
        angle = -angle
    rotated_horizontal = horizontal * math.cos(angle) - vertical * math.sin(angle)
    rotated_vertical = horizontal * math.sin(angle) + vertical * math.cos(angle)
    if schematic and placement.get('isMirror'):
        rotated_horizontal = -rotated_horizontal
    return (round(placement.get('x', 0) + rotated_horizontal, 5),
            round(placement.get('y', 0) + rotated_vertical, 5))


class UnionFind:
    def __init__(self):
        self.parents = {}

    def root(self, value):
        self.parents.setdefault(value, value)
        if self.parents[value] != value:
            self.parents[value] = self.root(self.parents[value])
        return self.parents[value]

    def join(self, left, right):
        self.parents[self.root(left)] = self.root(right)


def schematic_terminals(rows, docs):
    attrs = attributes(rows)
    parts = components(rows, docs)
    wires = {header['id'] for header, body in records(rows, 'WIRE')}
    topology = UnionFind()
    groups = collections.defaultdict(list)
    for header, body in records(rows, 'LINE'):
        if body.get('lineGroup') in wires:
            start = (round(body['startX'], 5), round(body['startY'], 5))
            finish = (round(body['endX'], 5), round(body['endY'], 5))
            topology.join(start, finish)
            groups[body['lineGroup']].append((start, finish))
    pins = []
    labels = []
    for header, body in records(rows, 'COMPONENT'):
        props = attrs[header['id']]
        symbol = docs.get(props.get('Symbol'), [])
        symbol_attrs = attributes(symbol)
        for pin_header, pin_body in records(symbol, 'PIN'):
            if pin_body.get('partId') != body.get('partId'):
                continue
            point = transformed(pin_body['x'], pin_body['y'], body, schematic=True)
            topology.root(point)
            pin_props = symbol_attrs[pin_header['id']]
            if header['id'] in parts and pin_props.get('Pin Number'):
                pins.append((parts[header['id']]['ref'] + '.' + str(pin_props['Pin Number']), point, pin_props.get('Pin Name', '')))
            label = props.get('Global Net Name') or props.get('NET')
            if label:
                labels.append((point, label))
    points = list(topology.parents)
    for segments in groups.values():
        for start, finish in segments:
            for point in points:
                if point == start or point == finish:
                    continue
                cross = (point[0] - start[0]) * (finish[1] - start[1]) - (point[1] - start[1]) * (finish[0] - start[0])
                if abs(cross) < 1e-4 and min(start[0], finish[0]) - 1e-5 <= point[0] <= max(start[0], finish[0]) + 1e-5 and min(start[1], finish[1]) - 1e-5 <= point[1] <= max(start[1], finish[1]) + 1e-5:
                    topology.join(start, point)
    nets = collections.defaultdict(set)
    for group, segments in groups.items():
        if attrs[group].get('NET') and segments:
            nets[topology.root(segments[0][0])].add(attrs[group]['NET'])
    for point, label in labels:
        nets[topology.root(point)].add(label)
    terminal_groups = collections.defaultdict(list)
    for terminal, point, name in pins:
        terminal_groups[topology.root(point)].append(terminal)
    output = {}
    for terminal, point, name in pins:
        root = topology.root(point)
        output[terminal] = {'nets': sorted(nets[root]), 'connected': sorted(terminal_groups[root]), 'pin_name': name}
    return parts, output


def arc_points(start, finish, angle):
    if start == finish or abs(angle) < 1e-7:
        return [start, finish]
    offset = .5 / math.tan(math.radians(angle) / 2)
    center = ((start[0] + finish[0]) / 2 - (finish[1] - start[1]) * offset,
              (start[1] + finish[1]) / 2 + (finish[0] - start[0]) * offset)
    delta = (start[0] - center[0], start[1] - center[1])
    radius = math.hypot(*delta)
    error_angle = math.degrees(2 * math.acos(max(-1, 1 - .002 / .0254 / radius))) if radius else 4
    count = max(1, math.ceil(abs(angle) / min(4, max(error_angle, .0001))))
    return [start] + [(center[0] + delta[0] * math.cos(math.radians(angle) * step / count) - delta[1] * math.sin(math.radians(angle) * step / count),
                       center[1] + delta[0] * math.sin(math.radians(angle) * step / count) + delta[1] * math.cos(math.radians(angle) * step / count))
                      for step in range(1, count)] + [finish]


def path_points(path, scale=1):
    if path[0] in ('R', 'RECT'):
        horizontal, vertical, width, height = path[1:5]
        return [(scale * horizontal, scale * vertical), (scale * (horizontal + width), scale * vertical),
                (scale * (horizontal + width), scale * (vertical - height)), (scale * horizontal, scale * (vertical - height)),
                (scale * horizontal, scale * vertical)]
    if path[0] in ('C', 'CIRCLE'):
        return [(scale * (path[1] + path[3] * math.cos(step * math.pi / 32)),
                 scale * (path[2] + path[3] * math.sin(step * math.pi / 32))) for step in range(65)]
    output = [(path[0] * scale, path[1] * scale)]
    index = 2
    while index < len(path):
        token = path[index]
        if token == 'L':
            index += 1
        elif token == 'ARC':
            angle, horizontal, vertical = path[index + 1:index + 4]
            output.extend(arc_points(output[-1], (horizontal * scale, vertical * scale), angle)[1:])
            index += 4
        else:
            output.append((token * scale, path[index + 1] * scale))
            index += 2
    return output


def placed_pad(body, identity, net, placement, component=None):
    layer = body.get('layerId', placement.get('layerId'))
    if 'layerId' in body and placement.get('layerId') == 2 and layer in (1, 2):
        layer = 3 - layer
    return {'terminal': identity, 'component': component, 'net': net,
            'center': transformed(body['centerX'], body['centerY'], placement),
            'layer': layer, 'shape': body, 'placement': placement}


def inspect_native(filename):
    docs = documents(filename)
    boards = [rows for rows in docs.values() if rows[0][1].get('docType') == 'PCB']
    pages = [rows for rows in docs.values() if rows[0][1].get('docType') == 'SCH_PAGE']
    summary = {'sha256': digest(filename), 'document_counts': dict(collections.Counter(rows[0][1].get('docType') for rows in docs.values()))}
    all_schematic_parts = {}
    schematic_pins = {}
    for rows in pages:
        parts, pins = schematic_terminals(rows, docs)
        all_schematic_parts.update({part['ref']: part for part in parts.values()})
        schematic_pins.update(pins)
    pcb_parts = {}
    pcb_pins = {}
    traces = []
    pads = []
    holes = []
    outlines = []
    outline_paths = []
    for rows in boards:
        parts = components(rows, docs)
        pcb_parts.update({part['ref']: part for part in parts.values()})
        pad_nets = {tuple(json.loads(header['id'])[1:]): body.get('padNet', '') for header, body in records(rows, 'PAD_NET')}
        for part_id, part in parts.items():
            footprint = docs.get(part['attributes'].get('Footprint'), [])
            for header, body in records(footprint, 'PAD'):
                number = str(body.get('num', ''))
                net = pad_nets.get((part_id, number, header['id']), '')
                terminal = f"{part['ref']}.{number}"
                if net:
                    pcb_pins[terminal] = net
                pads.append(placed_pad(body, terminal, net, part['placement'], part['ref']))
        for header, body in rows:
            kind = header['type']
            if kind == 'PAD':
                identity = f"board-pad:{rows[0][1]['uuid']}:{header['id']}"
                pads.append(placed_pad(body, identity, body.get('netName', ''), {'x': 0, 'y': 0}))
            elif kind == 'VIA':
                diameter = body.get('holeDiameter')
                if type(diameter) not in (int, float) or not math.isfinite(diameter) or diameter <= 0:
                    raise InvalidNative(f"Via {header['id']}: holeDiameter must be finite and positive; got {diameter!r}")
            elif kind in ('LINE', 'ARC'):
                points = [(body['startX'], body['startY']), (body['endX'], body['endY'])]
                if kind == 'ARC':
                    points = arc_points(*points, body['angle'])
                if body.get('layerId') == 11:
                    outlines.extend(points)
                    outline_paths.append(points)
                if body.get('netName'):
                    traces.append({'net': body['netName'], 'layer': body['layerId'], 'width_mm': round(body['width'] * .0254, 6),
                                   'length_mm': sum(math.dist(start, finish) for start, finish in zip(points, points[1:])) * .0254, 'points': points})
            elif kind == 'POLY' and body.get('layerId') == 11:
                points = path_points(body['path'])
                outlines.extend(points)
                outline_paths.append(points)
            elif kind == 'FILL' and body.get('layerId') == 11:
                for path in body['path']:
                    points = path_points(path)
                    outlines.extend(points)
                    outline_paths.append(points)
            elif kind == 'FILL' and body.get('layerId') == 12:
                for path in body['path']:
                    if path and path[0] == 'CIRCLE':
                        holes.append({'primitive': header['id'], 'shape': 'ROUND',
                                      'center_mm': [round(coordinate * .0254, 5) for coordinate in path[1:3]],
                                      'dimensions_mm': [round(2 * path[3] * .0254, 5)] * 2})
    for pad in pads:
        body = pad['shape']
        hole = pad_hole(body, pad['terminal'])
        if hole is not None:
            holes.append({'source': pad['terminal'], 'component': pad['component'],
                          'center_mm': [round(value * .0254, 5) for value in pad['center']],
                          'shape': hole['holeType'], 'plated': body.get('plated', True),
                          'dimensions_mm': [round(hole[dimension] * .0254, 5) for dimension in ('width', 'height')]})
    mismatches = []
    unnamed = []
    schematic_topology = UnionFind()
    for terminal, pin in schematic_pins.items():
        for peer in pin['connected']:
            schematic_topology.join(terminal, peer)
        for net in pin['nets']:
            schematic_topology.join(terminal, 'net:' + net)
    schematic_groups = collections.defaultdict(set)
    for terminal in schematic_pins:
        schematic_groups[schematic_topology.root(terminal)].add(terminal)
    label_differences = []
    for terminal, net in pcb_pins.items():
        schematic = schematic_pins.get(terminal)
        if schematic is None:
            mismatches.append([terminal, 'missing schematic terminal', net])
        else:
            peers = {pcb_pins[peer] for peer in schematic_groups[schematic_topology.root(terminal)] if peer in pcb_pins}
            if len(peers) > 1:
                mismatches.append([terminal, 'schematic wire shorts distinct PCB nets', sorted(peers)])
            if schematic['nets'] and net not in schematic['nets']:
                label_differences.append([terminal, schematic['nets'], net])
            if not schematic['nets']:
                unnamed.append(terminal)
    values = []
    for reference in sorted(set(pcb_parts) & set(all_schematic_parts)):
        pcb_attrs = pcb_parts[reference]['attributes']
        sch_attrs = all_schematic_parts[reference]['attributes']
        for key in ('Value', 'Manufacturer Part', 'Footprint'):
            if pcb_attrs.get(key) and sch_attrs.get(key) and pcb_attrs[key] != sch_attrs[key]:
                values.append([reference, key, sch_attrs[key], pcb_attrs[key]])
    summary.update(schematic_components=len(all_schematic_parts), pcb_components=len(pcb_parts),
                   pcb_terminals=len(pcb_pins), schematic_terminals=len(schematic_pins),
                   missing_pcb_components=sorted(set(all_schematic_parts) - set(pcb_parts)),
                   missing_schematic_components=sorted(set(pcb_parts) - set(all_schematic_parts)),
                   terminal_discrepancies=mismatches, value_discrepancies=values,
                   net_label_differences=label_differences,
                   unnamed_schematic_terminals=len(unnamed),
                   trace_count=len(traces), via_count=sum(len(records(rows, 'VIA')) for rows in boards),
                   poured_regions=sum(len(records(rows, 'POURED')) for rows in boards), holes=holes)
    if outlines:
        summary['outline_extents_mm'] = [round((max(point[axis] for point in outlines) - min(point[axis] for point in outlines)) * .0254, 4) for axis in (0, 1)]
    net_stats = collections.defaultdict(lambda: {'trace_length_mm': 0, 'min_width_mm': math.inf, 'layers': set(), 'terminals': []})
    for trace in traces:
        stat = net_stats[trace['net']]
        stat['trace_length_mm'] += trace['length_mm']
        stat['min_width_mm'] = min(stat['min_width_mm'], trace['width_mm'])
        stat['layers'].add(trace['layer'])
    for terminal, net in pcb_pins.items():
        net_stats[net]['terminals'].append(terminal)
    for pad in pads:
        if pad['component'] is None and pad['net']:
            net_stats[pad['net']].setdefault('board_pads', []).append(pad['terminal'])
    for stat in net_stats.values():
        stat['layers'] = sorted(stat['layers'])
        stat['trace_length_mm'] = round(stat['trace_length_mm'], 4)
        if not math.isfinite(stat['min_width_mm']):
            stat['min_width_mm'] = None
    return {'summary': summary, 'parts': pcb_parts, 'schematic_parts': all_schematic_parts,
            'pcb_pins': pcb_pins, 'schematic_pins': schematic_pins, 'nets': dict(net_stats),
            'boards': boards, 'pages': pages, 'docs': docs, 'pads': pads, 'traces': traces,
            'outline_paths': outline_paths}


def render_board(native, destination):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plot
    from matplotlib.collections import LineCollection
    colors = {1: '#d55555', 2: '#487cd8', 15: '#c5a64c', 16: '#45ac77'}
    figure, axes = plot.subplots(2, 2, figsize=(14, 8), dpi=130)
    for layer, axis in zip(colors, axes.flat):
        traces = [trace for trace in native['traces'] if trace['layer'] == layer]
        if traces:
            axis.add_collection(LineCollection([trace['points'] for trace in traces], colors=colors[layer], linewidths=[max(.3, min(3, trace['width_mm'] * 2)) for trace in traces]))
        selected = [pad for pad in native['pads'] if pad['layer'] == layer or pad_hole(pad['shape'], pad['terminal']) is not None]
        if selected:
            axis.scatter([pad['center'][0] for pad in selected], [pad['center'][1] for pad in selected], s=2, c='#333333')
        for reference, part in native['parts'].items():
            placement = part['placement']
            if placement.get('layerId') == layer and (reference.startswith('U') or reference.startswith('L') or reference.startswith('Q')):
                axis.text(placement['x'], placement['y'], reference, fontsize=4)
        axis.autoscale()
        axis.set_aspect('equal')
        axis.set_title(f'Native routed centerlines / pads, layer {layer}; pours not shown')
    figure.tight_layout()
    figure.savefig(destination)
    plot.close(figure)


def conductive_layers(native):
    valid = {1, 2, *range(15, 47)}
    layers = {trace['layer'] for trace in native['traces']} & valid
    order = {}
    for rows in native['boards']:
        for header, body in rows:
            kind = header['type']
            if kind in ('LAYER', 'LAYER_PHYS'):
                layer = json.loads(header['id'])[1]
                if layer in valid:
                    if kind == 'LAYER_PHYS':
                        layers.add(layer)
                        order[layer] = body.get('zIndex', layer)
                    elif body.get('use'):
                        layers.add(layer)
            elif kind in ('LINE', 'ARC', 'POUR', 'FILL', 'TEARDROP', 'PAD'):
                if body.get('layerId') in valid:
                    layers.add(body['layerId'])
    layers.update(pad['layer'] for pad in native['pads'] if pad['layer'] in valid)
    return sorted(layers, key=lambda layer: order.get(layer, 0 if layer == 1 else 1000 if layer == 2 else layer))


def via_layers(body, layers):
    start = body.get('startLayerId', body.get('startLayer'))
    finish = body.get('endLayerId', body.get('endLayer'))
    via_type = body.get('viaType', 'NORMAL')
    if isinstance(via_type, (list, tuple)) and len(via_type) == 2:
        start, finish = via_type
    elif isinstance(via_type, dict):
        start = via_type.get('startLayerId', start)
        finish = via_type.get('endLayerId', finish)
    if start is not None and finish is not None:
        if start not in layers or finish not in layers:
            raise RuntimeError(f'Cannot resolve native via span {start!r}..{finish!r} in stack {layers}')
        lower, upper = sorted((layers.index(start), layers.index(finish)))
        span = layers[lower:upper + 1]
    elif via_type in ('NORMAL', 'THROUGH', None):
        span = layers
    else:
        raise RuntimeError(f'Unresolved native via span: {via_type!r}; not candidate disconnection evidence')
    unused = body.get('unusedInnerLayers', [])
    return [layer for layer in span if layer not in unused]


def pad_layers(pad, layers):
    if pad_hole(pad['shape'], pad['terminal']) is not None and pad['shape'].get('plated', True):
        return layers
    return [pad['layer']] if pad['layer'] in layers else []


def native_geometry(native):
    from shapely import make_valid
    from shapely.affinity import rotate, scale, translate
    from shapely.geometry import LineString, Point, Polygon, box
    from shapely.ops import unary_union
    shapes = collections.defaultdict(list)
    links = collections.defaultdict(list)
    layers = conductive_layers(native)
    holes = []
    inactive_poured_caches = []
    pad_geometry = {}

    def region(path, multiplier=1):
        return make_valid(Polygon(path_points(path, multiplier)))

    def fill_paths(body):
        paths = body['path']
        return paths if paths and isinstance(paths[0], list) else [paths]

    for reference, part in native.get('parts', {}).items():
        placement = part['placement']
        for header, body in records(native['docs'].get(part['attributes'].get('Footprint'), []), 'FILL'):
            if body.get('layerId') != 12:
                continue
            for path in fill_paths(body):
                hole_shape = region(path)
                if placement.get('layerId') == 2:
                    hole_shape = scale(hole_shape, xfact=1, yfact=-1, origin=(0, 0))
                hole_shape = translate(rotate(hole_shape, placement.get('angle', 0), origin=(0, 0)), placement['x'], placement['y'])
                holes.append({'source': reference + ':' + header['id'], 'shape': hole_shape, 'plated': False, 'layers': layers})

    for pad in native['pads']:
        raw = pad['shape']
        hole = pad_hole(raw, pad['terminal'])
        default = raw['defaultPad']
        horizontal, vertical = raw['centerX'], raw['centerY']
        if default['padType'] == 'POLYGON':
            shape = region(default['path'])
        else:
            width, height = default['width'], default['height']
            if default['padType'] in ('OVAL', 'ELLIPSE'):
                radius = min(width, height) / 2
                endpoints = [(horizontal - width / 2 + radius, vertical), (horizontal + width / 2 - radius, vertical)] if width >= height else [(horizontal, vertical - height / 2 + radius), (horizontal, vertical + height / 2 - radius)]
                shape = LineString(endpoints).buffer(radius) if endpoints[0] != endpoints[1] else Point(horizontal, vertical).buffer(radius)
            elif default['padType'] in ('ROUND', 'CIRCLE'):
                shape = Point(horizontal, vertical).buffer(width / 2)
            else:
                shape = box(horizontal - width / 2, vertical - height / 2, horizontal + width / 2, vertical + height / 2)
                radius = default.get('radius', 0)
                if radius:
                    radius = min(radius, width / 2, height / 2)
                    shape = shape.buffer(-radius).buffer(radius)
            shape = rotate(shape, raw.get('padAngle', 0), origin=(horizontal, vertical))
        placement = pad['placement']
        if placement.get('layerId') == 2:
            shape = scale(shape, xfact=1, yfact=-1, origin=(0, 0))
        shape = translate(rotate(shape, placement.get('angle', 0), origin=(0, 0)), placement['x'], placement['y'])
        pad_geometry[pad['terminal']] = {'shape': shape, 'layers': pad_layers(pad, layers)}
        for layer in pad_layers(pad, layers):
            shapes[pad['net'], layer].append(shape)
        if hole is not None and raw.get('plated', True):
            links[pad['net']].append((pad['center'], pad_layers(pad, layers)))
        if hole is not None:
            width, height = hole['width'], hole['height']
            radius = min(width, height) / 2
            offset = max(width, height) / 2 - radius
            endpoints = [(horizontal - offset, vertical), (horizontal + offset, vertical)] if width >= height else [(horizontal, vertical - offset), (horizontal, vertical + offset)]
            hole_shape = LineString(endpoints).buffer(radius) if offset else Point(horizontal, vertical).buffer(radius)
            hole_angle = (raw.get('padAngle', 0) + raw['relativeAngle'] if 'relativeAngle' in raw
                          else raw.get('holeAngle', raw.get('padAngle', 0)))
            hole_shape = rotate(hole_shape, hole_angle, origin=(horizontal, vertical))
            if placement.get('layerId') == 2:
                hole_shape = scale(hole_shape, xfact=1, yfact=-1, origin=(0, 0))
            hole_shape = translate(rotate(hole_shape, placement.get('angle', 0), origin=(0, 0)), placement['x'], placement['y'])
            holes.append({'source': pad['terminal'], 'shape': hole_shape, 'plated': raw.get('plated', True), 'layers': layers})
    for trace in native['traces']:
        if trace['layer'] in layers:
            shapes[trace['net'], trace['layer']].append(LineString(trace['points']).buffer(trace['width_mm'] / .0254 / 2))
    for rows in native['boards']:
        pours = dict((header['id'], body) for header, body in records(rows, 'POUR'))
        for header, body in rows:
            kind = header['type']
            if kind == 'VIA':
                center = (body['centerX'], body['centerY'])
                span = via_layers(body, layers)
                net = body.get('netName', '')
                links[net].append((center, span))
                for layer in span:
                    shapes[net, layer].append(Point(center).buffer(body['viaDiameter'] / 2))
                holes.append({'source': header['id'], 'shape': Point(center).buffer(body['holeDiameter'] / 2), 'plated': True, 'layers': span})
            elif kind == 'FILL' and body.get('layerId') == 12:
                for path in fill_paths(body):
                    holes.append({'source': header['id'], 'shape': region(path), 'plated': False, 'layers': layers})
            elif kind in ('FILL', 'TEARDROP') and body.get('netName') and body.get('layerId') in layers:
                for path in fill_paths(body) if kind == 'FILL' else [body['path']]:
                    shapes[body['netName'], body['layerId']].append(region(path))
            elif kind == 'POURED':
                owner = pours.get(json.loads(header['id'])[1])
                if not owner:
                    inactive_poured_caches.append(header['id'])
                    continue
                for fill in body['pourFill']:
                    if fill['fill']:
                        pieces = [region(path, 10) for path in fill['path']]
                        shape = pieces[0]
                        for hole in pieces[1:]:
                            shape = shape.symmetric_difference(hole)
                        shape = shape.buffer(owner.get('pourType', {}).get('fineness', 0) / 2)
                    else:
                        shape = unary_union([LineString(path_points(path, 10)).buffer(5 * fill['strokeWidth']) for path in fill['path']])
                    shapes[owner['netName'], owner['layerId']].append(shape)
    return {'layers': layers, 'shapes': shapes, 'links': links, 'holes': holes,
            'inactive_poured_caches': inactive_poured_caches, 'pad_geometry': pad_geometry}


def copper_audit(native, geometry=None):
    from shapely.geometry import Point
    from shapely.ops import unary_union
    geometry = geometry or native_geometry(native)
    shapes, links, layers = (geometry[key] for key in ('shapes', 'links', 'layers'))
    islands = {}
    for key, pieces in shapes.items():
        merged = unary_union(pieces).buffer(.03)
        islands[key] = list(merged.geoms) if merged.geom_type == 'MultiPolygon' else [merged]
    failures = []
    for net in sorted(native['nets']):
        topology = UnionFind()
        for center, span in links[net]:
            touched = []
            point = Point(center)
            for layer in span:
                touched.extend((layer, index) for index, shape in enumerate(islands.get((net, layer), [])) if shape.covers(point))
            for item in touched[1:]:
                topology.join(touched[0], item)
        pad_roots = collections.defaultdict(list)
        for pad in native['pads']:
            if pad['net'] != net:
                continue
            point = Point(pad['center'])
            touched = [(layer, index) for layer in pad_layers(pad, layers)
                       for index, shape in enumerate(islands.get((net, layer), [])) if shape.covers(point)]
            if touched:
                pad_roots[topology.root(touched[0])].append(pad['terminal'])
            else:
                pad_roots[('unlanded', pad['terminal'])].append(pad['terminal'])
        if len(pad_roots) > 1:
            failures.append({'net': net, 'islands_with_pads': list(pad_roots.values())})
    return {'method': 'Independent pad/track/via/actual-poured copper union, including the pour fineness boundary stroke. Active stack and copper primitives determine layers, including plane-only layers. Vias join only their span and plated pads join across the stack. Cached fills whose owner has been deleted are inactive, not live board copper. Curves sampled at 4 degrees; joining tolerance 0.03 mil. This is connectivity evidence, not a replacement for native active-rule DRC.',
            'conductive_layer_order': layers,
            'inactive_poured_caches_without_live_owner': geometry['inactive_poured_caches'],
            'nets_checked': len(native['nets']), 'disconnected_net_candidates': failures,
            'copper_area_mm2_by_layer': {str(layer): round(sum(unary_union(parts).area for (net, current_layer), parts in shapes.items() if current_layer == layer) * .0254 ** 2, 3) for layer in layers}}
