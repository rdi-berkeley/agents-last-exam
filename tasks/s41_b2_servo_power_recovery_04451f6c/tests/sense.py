import collections
import heapq
import math
import re

from shapely.geometry import LineString, Point
from shapely.ops import unary_union
from shapely.strtree import STRtree

from evidence import resistance_ohms
from native import pad_hole, records, via_layers


SCALE = .0254


def inductor_nets(native):
    selected = set()
    for reference, part in native['parts'].items():
        attributes = part['attributes']
        if reference.startswith('L') or re.search(r'inductor|[\duµ]H\b', ' '.join(str(attributes.get(key, '')) for key in ('Type', 'Description', 'Value')), re.I):
            selected.add(reference)
    output = collections.defaultdict(list)
    for pad in native['pads']:
        reference = pad['terminal'].rsplit('.', 1)[0]
        if reference in selected:
            output[reference].append(pad['net'])
    return output


def sense_devices(native):
    from sense_topology import sense_devices as discover_sense_devices
    power_nets = {net for nets in inductor_nets(native).values() for net in nets}
    return discover_sense_devices(native, power_nets)


def shunt_candidates(native):
    return [candidate for candidate in sense_devices(native) if candidate['resistance_ohm'] is not None]


def controller_context(native):
    by_part = collections.defaultdict(list)
    power_nets = {net for nets in inductor_nets(native).values() for net in nets}
    for terminal, net in native['pcb_pins'].items():
        pin_name = native['schematic_pins'].get(terminal, {}).get('pin_name', '')
        relevance = bool(re.search(r'sense|isns|cs\d|csp|csn', pin_name + ' ' + net, re.I))
        by_part[terminal.rsplit('.', 1)[0]].append({'terminal': terminal, 'net': net, 'pin_name': pin_name,
                                                 'sense_label': relevance, 'power_net': net in power_nets})
    controllers = [(reference, pins) for reference, pins in by_part.items() if len(pins) >= 10]
    controllers.sort(key=lambda item: (-sum(pin['sense_label'] for pin in item[1]), -sum(pin['power_net'] for pin in item[1]), item[0]))
    return [{'reference': reference, 'terminal_count': len(pins),
             'attributes': {key: str(native['parts'][reference]['attributes'].get(key, ''))[:512] for key in ('Value', 'Manufacturer Part')},
             'terminals': sorted(pins, key=lambda pin: (not pin['sense_label'], not pin['power_net'], pin['terminal']))[:32]}
            for reference, pins in controllers[:4]]


def line_parts(shape):
    if shape.geom_type == 'LineString':
        return [shape]
    return [part for child in getattr(shape, 'geoms', []) for part in line_parts(child)]


def trace_graph(native, geometry, net):
    adjacency = collections.defaultdict(dict)
    coordinates = {}
    layers = collections.defaultdict(list)
    contacts = collections.defaultdict(list)

    def vertex(layer, point):
        node = (str(layer), round(point[0], 5), round(point[1], 5))
        coordinates[node] = (layer, tuple(point))
        return node

    def connect(first, second, distance):
        adjacency[first][second] = min(distance, adjacency[first].get(second, math.inf))
        adjacency[second][first] = min(distance, adjacency[second].get(first, math.inf))

    for trace in native['traces']:
        if trace['net'] == net:
            layers[trace['layer']].append(LineString(trace['points']))
    terminals = {}
    for pad in native['pads']:
        if pad['net'] != net:
            continue
        descriptor = geometry['pad_geometry'][pad['terminal']]
        terminals[pad['terminal']] = []
        for layer in descriptor['layers']:
            node = ('pad', pad['terminal'], str(layer))
            coordinates[node] = (layer, tuple(pad['center']))
            terminals[pad['terminal']].append(node)
            contacts[layer].append((node, descriptor['shape']))
        if pad_hole(pad['shape'], pad['terminal']) is not None and pad['shape'].get('plated', True):
            for first, second in zip(terminals[pad['terminal']], terminals[pad['terminal']][1:]):
                connect(first, second, 0)
    via_contacts = {}
    for board in native.get('boards', []):
        for header, body in records(board, 'VIA'):
            if body.get('netName') == net:
                center = (body['centerX'], body['centerY'])
                via_contacts[(center, tuple(via_layers(body, geometry['layers'])))] = Point(center).buffer(body['viaDiameter'] / 2)
    for index, (center, span) in enumerate(geometry['links'].get(net, [])):
        nodes = []
        for layer in span:
            node = ('via', str(index), str(layer))
            coordinates[node] = (layer, tuple(center))
            contacts[layer].append((node, via_contacts.get((tuple(center), tuple(span)), Point(center).buffer(.001))))
            nodes.append(node)
        for first, second in zip(nodes, nodes[1:]):
            connect(first, second, 0)
    for layer, layer_contacts in contacts.items():
        shapes = [shape for node, shape in layer_contacts]
        tree = STRtree(shapes)
        for index, (node, shape) in enumerate(layer_contacts):
            for other in tree.query(shape, predicate='intersects'):
                if other <= index:
                    continue
                neighbor = layer_contacts[other][0]
                connect(node, neighbor, math.dist(coordinates[node][1], coordinates[neighbor][1]) * SCALE)
    for layer, traces in layers.items():
        for line in line_parts(unary_union(traces)):
            positions = {0.0, line.length}
            traveled = 0.0
            for first, second in zip(line.coords, list(line.coords)[1:]):
                traveled += math.dist(first, second)
                positions.add(traveled)
            attached = []
            for contact, shape in contacts[layer]:
                intersection = line.intersection(shape)
                if intersection.is_empty:
                    continue
                points = [intersection] if intersection.geom_type == 'Point' else [Point(point) for segment in line_parts(intersection) for point in (segment.coords[0], segment.coords[-1])]
                for point in points:
                    distance = line.project(point)
                    positions.add(distance)
                    attached.append((contact, distance))
            nodes = [(distance, vertex(layer, line.interpolate(distance).coords[0])) for distance in sorted(positions)]
            for (first_distance, first), (second_distance, second) in zip(nodes, nodes[1:]):
                connect(first, second, (second_distance - first_distance) * SCALE)
            for contact, distance in attached:
                node = vertex(layer, line.interpolate(distance).coords[0])
                connect(contact, node, math.dist(coordinates[contact][1], coordinates[node][1]) * SCALE)
    return adjacency, coordinates, terminals


def shortest_path(graph, start_terminal, end_terminal):
    adjacency, coordinates, terminals = graph
    starts = terminals.get(start_terminal, [])
    targets = set(terminals.get(end_terminal, []))
    queue = [(0.0, node) for node in starts]
    heapq.heapify(queue)
    best = {node: 0.0 for node in starts}
    previous = {}
    while queue:
        distance, node = heapq.heappop(queue)
        if distance != best[node]:
            continue
        if node in targets:
            route = [node]
            while route[-1] in previous:
                route.append(previous[route[-1]])
            route.reverse()
            points = [coordinates[entry] for entry in route]
            return {'from': start_terminal, 'to': end_terminal, 'planar_length_mm': round(distance, 4),
                    'layers': sorted({point[0] for point in points}),
                    'path_mm': [[layer, round(point[0] * SCALE, 5), round(point[1] * SCALE, 5)] for layer, point in points]}
        for neighbor, weight in adjacency[node].items():
            candidate = distance + weight
            if candidate < best.get(neighbor, math.inf):
                best[neighbor] = candidate
                previous[neighbor] = node
                heapq.heappush(queue, (candidate, neighbor))
    return None


def route_lines(route):
    by_layer = collections.defaultdict(list)
    if 'segments' in route:
        for segment in route['segments']:
            for layer, lines in route_lines(segment).items():
                by_layer[layer].append(lines)
        return {layer: unary_union(lines) for layer, lines in by_layer.items()}
    for first, second in zip(route['path_mm'], route['path_mm'][1:]):
        if first[0] == second[0] and first[1:] != second[1:]:
            by_layer[first[0]].append(LineString([first[1:], second[1:]]))
    return {layer: unary_union(lines) for layer, lines in by_layer.items()}


def sense_audit(native, geometry, stage):
    from shapely.affinity import scale

    devices = sense_devices(native)
    candidates = [candidate for candidate in devices if candidate['resistance_ohm'] is not None]
    alternatives = [candidate for candidate in devices if candidate['resistance_ohm'] is None]
    selected = candidates[:4] + alternatives[:max(0, 4 - len(candidates))]
    graphs = {}
    rows = []
    noisy_nets = set()
    inductor_pins = inductor_nets(native)
    sense_nets = {pad['net'] for candidate in selected if candidate['shunt'] not in inductor_pins for pad in candidate['pads']}
    for nets in inductor_pins.values():
        if set(nets) & sense_nets:
            noisy_nets.update(set(nets) - sense_nets)
    for net in native['nets']:
        if re.match(r'^(?:SW|HO|LO|GH|GL|HB|BOOT)(?:\d|_|$)', net.upper()) and net not in sense_nets:
            noisy_nets.add(net)
    noisy_shapes = {key: scale(unary_union(shapes), xfact=SCALE, yfact=SCALE, origin=(0, 0))
                    for key, shapes in geometry['shapes'].items() if key[0] in noisy_nets}
    for candidate in selected:
        entry = {key: candidate[key] for key in ('shunt', 'resistance_ohm', 'controllers', 'recognition', 'native_attributes', 'connection_limits', 'endpoint_alternatives')}
        entry['legs'] = []
        for pad, connection in zip(candidate['pads'], candidate['connections']):
            net = pad['net']
            segments = []
            checks = []
            for segment in reversed(connection['segments'] if connection else []):
                if segment['net'] not in graphs:
                    graphs[segment['net']] = trace_graph(native, geometry, segment['net'])
                route = shortest_path(graphs[segment['net']], segment['to'], segment['from'])
                checks.append({**segment, 'centerline_witness': route is not None})
                if route:
                    route['net'] = segment['net']
                    segments.append(route)
            endpoints = [connection['controller_terminal']] if connection else []
            leg = {'net': net, 'shunt_terminal': pad['terminal'],
                   'pad_center_mm': [round(coordinate * SCALE, 5) for coordinate in pad['center']],
                   'controller_candidates': endpoints, 'traced_endpoint_count': int(bool(checks) and all(check['centerline_witness'] for check in checks)),
                   'series_components': connection['series_components'] if connection else [], 'segment_checks': checks}
            if segments:
                route = {'from': connection['controller_terminal'], 'to': pad['terminal'], 'segments': segments,
                         'complete': all(check['centerline_witness'] for check in checks),
                         'planar_length_mm': round(sum(segment['planar_length_mm'] for segment in segments), 4),
                         'path_mm': [point for segment in segments for point in segment['path_mm']]}
                leg['route'] = route
                lines = route_lines(route)
                by_net = collections.defaultdict(list)
                for segment in segments:
                    by_net[segment['net']].append(segment)
                net_lines = {segment_net: route_lines({'segments': pieces}) for segment_net, pieces in by_net.items()}
                width_lengths = collections.defaultdict(float)
                for trace in native['traces']:
                    relevant = net_lines.get(trace['net'], {}).get(trace['layer'])
                    if relevant is not None:
                        line = LineString([(point[0] * SCALE, point[1] * SCALE) for point in trace['points']])
                        width_lengths[trace['width_mm']] += line.intersection(relevant.buffer(.00002)).length
                leg['trace_width_length_mm'] = {str(width): round(length, 5) for width, length in sorted(width_lengths.items()) if length > .0001}
                tap = next((point for point in reversed(route['path_mm'][:-1]) if point[1:] != route['path_mm'][-1][1:]), None)
                leg['last_trace_contact_mm'] = tap if segments[-1]['to'] == pad['terminal'] else None
                contacts = []
                pad_shape = geometry['pad_geometry'][pad['terminal']]['shape']
                for trace in native['traces']:
                    if trace['net'] != net or trace['layer'] not in geometry['pad_geometry'][pad['terminal']]['layers']:
                        continue
                    line = LineString(trace['points'])
                    intersection = line.intersection(pad_shape)
                    if not intersection.is_empty:
                        contacts.append({'layer': trace['layer'], 'width_mm': trace['width_mm'],
                                         'bounds_mm': [round(value * SCALE, 5) for value in intersection.bounds]})
                leg['pad_trace_contacts'] = contacts
                distances = []
                for (noise_net, layer), shape in noisy_shapes.items():
                    if layer in lines:
                        distances.append({'net': noise_net, 'layer': layer, 'centerline_to_copper_mm': round(lines[layer].distance(shape), 5)})
                leg['closest_same_layer_noisy_copper'] = sorted(distances, key=lambda row: row['centerline_to_copper_mm'])[:6]
                leg['projected_noisy_copper_distance_mm'] = round(min(
                    (line.distance(shape) for line in lines.values() for shape in noisy_shapes.values()), default=math.inf), 5) if noisy_shapes else None
            if not leg['traced_endpoint_count']:
                leg['inspection_limit'] = 'A selected segment lacks a trace/pad/via centerline witness, or bounded topology selection did not resolve an endpoint. This is an extraction limitation, NOT evidence that the candidate failed its design check and NOT an electrical-open verdict. Inspect copper continuity, the retained submitted endpoint rows and native context. Pours may carry a route. Do not deduct merely for this limitation.'
            entry['legs'].append(leg)
        if all('route' in leg for leg in entry['legs']):
            first, second = [route_lines(leg['route']) for leg in entry['legs']]
            common_layers = set(first) & set(second)
            entry['pair_common_layers'] = sorted(common_layers)
            entry['pair_centerline_distance_mm'] = {str(layer): round(first[layer].distance(second[layer]), 5) for layer in sorted(common_layers)}
        rows.append(entry)
    audit = {'method': 'Independent trace/pad/via centerline witnesses for each conductor segment from controller through fitted series resistors to actual shunt lands. Component bodies are NEVER counted or drawn as copper. Topological endpoint pairing precedes geometry inspection; a broken route cannot be excused by switching to another endpoint with a shorter/complete witness. Planar lengths exclude component bodies and vertical travel. A centerline witness is not a coupling simulation. Tap contacts and noisy-copper distances are observations, not score thresholds. Copper continuity and retained submitted rows provide complementary evidence.',
             'candidate_count': len(candidates), 'inspected_count': sum(row['resistance_ohm'] is not None for row in rows),
             'alternative_candidate_count': len(alternatives), 'total_devices_inspected': len(rows),
             'selection': 'At most four typed low-ohmic or explicitly resistive alternative devices, inductor-connected first. Capacitors are not shunts or DC series bridges. Traverse typed resistors (including zero-ohm links), at most four series edges/128 states/32 endpoint paths per leg; all truncation counts are exposed. Select distinct pins on the same controller, preferring matching numbered sense channels and fewer series edges; preserve endpoint alternatives. Controllers need five physical terminals, not ten. Typed shunts without resolved controllers are retained rather than declared absent. These are bounded selection rules, not required architecture or score conditions.',
             'recognition_limit': 'This is a bounded evidence selection, not certification of the complete sense architecture. Zero recognized shunts is not proof of absent or correct routing. Review topology-only alternatives, controller context, native copper views and the reported architecture; unresolved resistance supplies no current-limit arithmetic.',
             'controller_context': controller_context(native),
             'noisy_nets': sorted(noisy_nets),
             'shunts': [row for row in rows if row['resistance_ohm'] is not None],
             'alternative_devices': [row for row in rows if row['resistance_ohm'] is None]}
    image = stage / 'sense-routes.png'
    if rows:
        render_sense(native, geometry, rows, noisy_nets, image)
    return audit, [str(image.resolve())] if rows else []


def render_sense(native, geometry, rows, noisy_nets, destination):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plot
    from matplotlib.collections import PatchCollection
    from matplotlib.path import Path as PlotPath
    from matplotlib.patches import PathPatch
    from shapely.geometry.polygon import orient

    figure, axes = plot.subplots(len(rows), 3, figsize=(18, 6 * len(rows)), dpi=125, squeeze=False)
    for row, axis_row in zip(rows, axes):
        colors = {net: color for leg, color in zip(row['legs'], ('#d52d2d', '#007c89'))
                  for net in {leg['net'], *(segment['net'] for segment in leg['segment_checks'])}}
        nets = set(colors)
        points = [point[1:] for leg in row['legs'] if 'route' in leg for point in leg['route']['path_mm']]
        if not points:
            points = [leg['pad_center_mm'] for leg in row['legs']]
        bounds = (min(point[0] for point in points) - 2, max(point[0] for point in points) + 2,
                  min(point[1] for point in points) - 2, max(point[1] for point in points) + 2)
        for panel, axis in enumerate(axis_row):
            if panel:
                center = row['legs'][panel - 1]['pad_center_mm']
                axis.set_xlim(center[0] - 3, center[0] + 3)
                axis.set_ylim(center[1] - 3, center[1] + 3)
            else:
                axis.set_xlim(*bounds[:2])
                axis.set_ylim(*bounds[2:])
            for (net, layer), shapes in geometry['shapes'].items():
                if net not in nets | noisy_nets:
                    continue
                if not panel and net in nets:
                    continue
                color = colors.get(net, '#9b5daf')
                patches = []
                for shape in shapes:
                    polygons = [shape] if shape.geom_type == 'Polygon' else [part for part in getattr(shape, 'geoms', []) if part.geom_type == 'Polygon']
                    for polygon in polygons:
                        polygon = orient(polygon, sign=1)
                        vertices = []
                        codes = []
                        for ring in [polygon.exterior, *polygon.interiors]:
                            vertices.extend([(point[0] * SCALE, point[1] * SCALE) for point in ring.coords])
                            codes.extend([PlotPath.MOVETO] + [PlotPath.LINETO] * (len(ring.coords) - 2) + [PlotPath.CLOSEPOLY])
                        patches.append(PathPatch(PlotPath(vertices, codes)))
                axis.add_collection(PatchCollection(patches, facecolors=color, edgecolors='none', alpha=.10))
            for leg in row['legs']:
                color = colors[leg['net']]
                if 'route' in leg:
                    for layer, lines in route_lines(leg['route']).items():
                        for line in line_parts(lines):
                            horizontal, vertical = line.xy
                            axis.plot(horizontal, vertical, color=color, linewidth=1.6, linestyle='-' if layer == 1 else '--')
                    start = leg['route']['path_mm'][0]
                    axis.annotate(leg['route']['from'], start[1:], fontsize=7, color=color)
                center = leg['pad_center_mm']
                axis.scatter(*center, s=20, color=color)
                axis.annotate(leg['shunt_terminal'], center, fontsize=8, color=color)
            axis.set_aspect('equal')
            axis.grid(alpha=.15)
            axis.set_xlabel('native X / mm')
            axis.set_ylabel('native Y / mm')
            label = row['shunt'] + (' (unresolved resistance)' if row['resistance_ohm'] is None else '')
            axis.set_title(label + ': ' + ('paired route witnesses / projected noisy copper' if not panel else f'tap {panel} / all-layer power copper'))
    figure.suptitle('Independent sense routes: red/teal legs; dashed = inner/bottom; purple = noisy copper projection. Projection overlap is not a same-layer short.', fontsize=11)
    figure.tight_layout(rect=(0, 0, 1, .97))
    figure.savefig(destination)
    plot.close(figure)
