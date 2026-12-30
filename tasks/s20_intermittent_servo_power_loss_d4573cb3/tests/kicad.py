import collections
import copy
import hashlib
import itertools
import json
import math
from pathlib import Path
import shutil
import statistics
import subprocess
import xml.etree.ElementTree as ET

import sexpdata
from PIL import Image, ImageDraw
from shapely import affinity, make_valid
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import unary_union

from copper import arc_geometry, children, corridor_width, inspect as connectivity, value
from dependencies import inspect_dependencies
from native import CandidateError


def read_board(path):
    try:
        root = sexpdata.loads(path.read_text(encoding='utf-8-sig'))
    except (ValueError, UnicodeDecodeError, sexpdata.ExpectClosingBracket, sexpdata.ExpectNothing) as error:
        raise CandidateError(f'Invalid KiCad file {path.name}: {error}') from error
    if not isinstance(root, list) or not root or str(root[0]) != 'kicad_pcb':
        raise CandidateError(f'{path.name} is not a KiCad board')
    return root


def canonical(node):
    if isinstance(node, dict):
        return {str(key): canonical(item) for key, item in node.items()}
    if isinstance(node, list):
        if node and str(node[0]) in {'uuid', 'tstamp', 'locked', 'path', 'generator', 'generator_version'}:
            return None
        return [result for item in node if (result := canonical(item)) is not None]
    if isinstance(node, float):
        if not math.isfinite(node):
            raise CandidateError('Non-finite KiCad geometry')
        rounded = round(node, 5)
        return int(rounded) if rounded.is_integer() else rounded
    return str(node) if isinstance(node, sexpdata.Symbol) else node


def digest(node):
    return hashlib.sha256(json.dumps(canonical(node), sort_keys=True).encode()).hexdigest()


def placement(footprint):
    transform = value(footprint, 'transform')
    if transform:
        return value(transform, 'translate'), value(transform, 'rotate', [0])[0]
    at = value(footprint, 'at', [0, 0, 0])
    return at[:2], at[2] if len(at) > 2 else 0


def position(point, footprint):
    center, degrees = placement(footprint)
    radians = math.radians(degrees)
    return [center[0] + point[0] * math.cos(radians) + point[1] * math.sin(radians),
            center[1] - point[0] * math.sin(radians) + point[1] * math.cos(radians)]


def component_map(root):
    result = {}
    for footprint in children(root, 'footprint'):
        properties = {item[1]: item[2] for item in children(footprint, 'property')}
        name = properties.get('Reference', '')
        if not name:
            continue
        center, angle = placement(footprint)
        pads = []
        for pad in children(footprint, 'pad'):
            pads.append({'pin': str(pad[1]), 'kind': str(pad[2]), 'shape': str(pad[3]),
                         'center_mm': position(value(pad, 'at')[:2], footprint),
                         'local_mm': value(pad, 'at'), 'size_mm': value(pad, 'size'),
                         'drill': canonical(value(pad, 'drill')), 'net': str(value(pad, 'net', [''])[0]),
                         'layers': canonical(value(pad, 'layers')),
                         'mask_margin_mm': value(pad, 'solder_mask_margin', [0])[0],
                         'paste_margin_mm': value(pad, 'solder_paste_margin', [0])[0]})
            if str(pad[3]) == 'trapezoid':
                pads[-1]['rect_delta_mm'] = canonical(value(pad, 'rect_delta', [0, 0]))
            elif str(pad[3]) == 'custom':
                pads[-1]['custom_geometry_sha256'] = digest([value(pad, 'options'), value(pad, 'primitives')])
        result[name] = {'uuid': value(footprint, 'uuid', [''])[0], 'position_mm': center, 'angle': angle,
                        'side': value(footprint, 'layer')[0], 'value': properties.get('Value', ''),
                        'footprint': footprint[1], 'pads': pads}
    return result


def graphical_geometry(node):
    kind = str(node[0]).replace('fp_', '').replace('gr_', '')
    if kind == 'line':
        return LineString([value(node, 'start'), value(node, 'end')])
    if kind == 'arc':
        return arc_geometry(node)
    if kind == 'circle':
        center, end = value(node, 'center'), value(node, 'end')
        return Point(center).buffer(math.dist(center, end), quad_segs=128).boundary
    if kind in {'poly', 'curve'}:
        points = [row[1:] for row in value(node, 'pts') if str(row[0]) == 'xy']
        if kind == 'curve':
            if len(points) != 4:
                raise CandidateError('A cubic KiCad outline curve needs four control points')
            curvature = max(math.hypot(*[6 * (points[index][axis] - 2 * points[index + 1][axis] + points[index + 2][axis]) for axis in [0, 1]]) for index in [0, 1])
            count = min(4096, max(16, math.ceil(math.sqrt(curvature / 0.0008))))
            return LineString([tuple(sum(math.comb(3, control) * (1 - step / count) ** (3 - control) * (step / count) ** control * points[control][axis] for control in range(4)) for axis in [0, 1]) for step in range(count + 1)])
        return LineString(points + ([points[0]] if kind == 'poly' else []))
    if kind == 'rect':
        start, end = value(node, 'start'), value(node, 'end')
        return LineString([start, [start[0], end[1]], end, [end[0], start[1]], start])
    raise RuntimeError(f'Inspector cannot interpret board outline primitive: {kind}')


def mechanical(root):
    outlines, mounts = [], []
    for node in root:
        if not isinstance(node, list) or not node:
            continue
        if str(node[0]).startswith('gr_') and value(node, 'layer', [''])[0] == 'Edge.Cuts':
            outlines.append(graphical_geometry(node))
        if str(node[0]) != 'footprint':
            continue
        center, angle = placement(node)
        for primitive in node:
            if isinstance(primitive, list) and primitive and str(primitive[0]).startswith('fp_') and value(primitive, 'layer', [''])[0] == 'Edge.Cuts':
                geometry = graphical_geometry(primitive)
                outlines.append(affinity.translate(affinity.rotate(geometry, -angle, origin=(0, 0)), *center))
        for pad in children(node, 'pad'):
            if str(pad[2]) == 'np_thru_hole':
                mounts.append({'position_mm': position(value(pad, 'at')[:2], node),
                               'drill': canonical(value(pad, 'drill')), 'rotation': value(pad, 'at')[2:]})
    return unary_union(outlines), mounts


def copper_summary(root):
    entries = collections.defaultdict(list)
    for kind in ['segment', 'arc', 'via', 'zone']:
        for node in children(root, kind):
            net = str(value(node, 'net', [''])[0])
            entries[net].append(node)
    result = {}
    for net, nodes in entries.items():
        counts = collections.Counter(str(node[0]) for node in nodes)
        widths = [value(node, 'width')[0] for node in nodes if str(node[0]) in {'segment', 'arc'}]
        fills = collections.defaultdict(float)
        for node in nodes:
            if str(node[0]) == 'zone':
                for polygon in children(node, 'filled_polygon'):
                    points = [row[1:] for row in value(polygon, 'pts') if str(row[0]) == 'xy']
                    if len(points) >= 3:
                        fills[value(polygon, 'layer')[0]] += Polygon(points).area
        result[net] = {'objects': dict(counts), 'minimum_track_width_mm': min(widths) if widths else None,
                       'filled_area_mm2_by_layer': dict(fills),
                       'via_sizes_mm': sorted(set((value(node, 'size')[0], value(node, 'drill')[0]) for node in nodes if str(node[0]) == 'via')),
                       'geometry_sha256': hashlib.sha256(''.join(sorted(digest(node) for node in nodes)).encode()).hexdigest()}
    return result


def schematic_map(path):
    root = ET.parse(path).getroot()
    mapping = {}
    for net in root.findall('./nets/net'):
        name = net.get('name')
        for node in net.findall('node'):
            mapping[node.get('ref') + '.' + node.get('pin')] = name
    return mapping


def run_native(arguments, cwd, log):
    process = subprocess.run(['kicad-cli-nightly', *map(str, arguments)], cwd=cwd,
                             capture_output=True, text=True, timeout=300)
    log.write_text(json.dumps({'arguments': list(map(str, arguments)), 'exit_code': process.returncode,
                              'stdout': process.stdout, 'stderr': process.stderr}, indent=2))
    if process.returncode:
        message = process.stdout + '\n' + process.stderr
        if any(fragment in message.lower() for fragment in ['failed to load', 'error loading', 'error parsing', 'unable to read']):
            raise CandidateError(message)
        raise RuntimeError(f'Native KiCad inspection failed, exit {process.returncode}: {message}')


def inspect_project(project, destination):
    project, destination = project.resolve(), destination.resolve()
    result = {}
    allowed = {'.kicad_pcb', '.kicad_pro', '.kicad_dru', '.kicad_sch', '.kicad_sym', '.kicad_mod', '.lib', '.dcm', '.mod'}
    def ignore(directory, names):
        return [name for name in names if (Path(directory) / name).is_file()
                and ((Path(name).suffix not in allowed and name not in {'sym-lib-table', 'fp-lib-table'})
                     or (Path(name).suffix in {'.kicad_pcb', '.kicad_pro'}
                         and (Path(directory).relative_to(project).as_posix(), Path(name).stem)
                         not in {('Arm', 'Arm'), ('Hand', 'Hand')}))]
    shutil.copytree(project, destination, ignore=ignore, dirs_exist_ok=True)
    for label in ['Arm', 'Hand']:
        folder = project / label
        for suffix in ['.kicad_pro', '.kicad_pcb', '.kicad_sch']:
            if not (folder / (label + suffix)).is_file():
                raise CandidateError(f'Missing {label}/{label}{suffix}')
        source_board = read_board(folder / (label + '.kicad_pcb'))
        try:
            settings = json.loads((folder / (label + '.kicad_pro')).read_text())
        except (json.JSONDecodeError, UnicodeDecodeError) as error:
            raise CandidateError(f'Invalid {label} project settings: {error}') from error
        dependencies = inspect_dependencies(project, label, source_board, settings)
        target = destination / label
        run_native(['sch', 'export', 'netlist', '--format', 'kicadxml', '-o', target / 'netlist.xml', target / (label + '.kicad_sch')],
                   target, target / 'netlist-command.json')
        run_native(['pcb', 'drc', '--refill-zones', '--save-board', '--format', 'json', '-o', target / 'drc.json', target / (label + '.kicad_pcb')],
                   target, target / 'drc-command.json')
        root = read_board(target / (label + '.kicad_pcb'))
        outline, mounts = mechanical(root)
        components = component_map(root)
        board_pins = {name + '.' + pad['pin']: pad['net'] for name, component in components.items() for pad in component['pads']}
        physical_nets = collections.defaultdict(set)
        for name, component in components.items():
            for pad in component['pads']:
                physical_nets[name + '.' + pad['pin']].add(pad['net'])
        schematic = schematic_map(target / 'netlist.xml')
        board_groups, schematic_groups = partitions(board_pins), partitions(schematic)
        mismatches = [{'pin': pin, 'board': board_pins.get(pin), 'schematic': net} for pin, net in schematic.items()
                      if board_groups.get(pin) != schematic_groups[pin]]
        mismatches.extend({'pin': pin, 'physical_pad_nets': sorted(nets), 'reason': 'Duplicate physical pads have conflicting assignments'}
                          for pin, nets in physical_nets.items() if len(nets) > 1)
        drc = json.loads((target / 'drc.json').read_text())
        diagnostic_groups = collections.defaultdict(list)
        for finding in drc.get('violations', []) + drc.get('unconnected_items', []):
            if finding.get('type') in {'shorting_items', 'unconnected_items', 'track_dangling', 'via_dangling'}:
                diagnostic_groups[finding['type']].append(finding)
        selected_findings = []
        for findings in diagnostic_groups.values():
            indexes = sorted({round(index * (len(findings) - 1) / 7) for index in range(min(8, len(findings)))}) if len(findings) > 8 else range(len(findings))
            selected_findings.extend(findings[index] for index in indexes)
        diagnostic_ids = {item['uuid'] for finding in selected_findings for item in finding.get('items', []) if 'uuid' in item}
        result[label] = {'dependencies': dependencies, 'components': components, 'pad_map': board_pins, 'schematic_map': schematic,
                         'schematic_mismatches': mismatches, 'outline': outline, 'mounts': mounts,
                         'copper': copper_summary(root), 'connectivity': connectivity(target / (label + '.kicad_pcb'), diagnostic_ids=diagnostic_ids),
                         'drc': drc, 'general': canonical(value(root, 'general')),
                         'setup': canonical(value(root, 'setup')),
                         'rules': (target / (label + '.kicad_dru')).read_text() if (target / (label + '.kicad_dru')).exists() else None,
                         'project_settings': json.loads((target / (label + '.kicad_pro')).read_text()),
                         'root': root, 'path': str(target / (label + '.kicad_pcb')),
                         'geometry': connectivity(target / (label + '.kicad_pcb'), geometry_only=True)}
    return result


def drc_summary(data):
    result = {}
    for section in ['violations', 'unconnected_items', 'schematic_parity']:
        grouped = collections.defaultdict(list)
        for item in data.get(section, []):
            grouped[item.get('type', 'unknown')].append(item)
        result[section] = {kind: {'count': len(items), 'examples': items[:3]} for kind, items in sorted(grouped.items())}
    return result


def diagnostic_changes(original, candidate):
    def fingerprints(board):
        net_pins = collections.defaultdict(list)
        for pin, net in board['pad_map'].items():
            net_pins[net].append(pin)
        aliases = {net: sorted(pins) for net, pins in net_pins.items() if net}
        def normalize_net(node):
            if isinstance(node, list):
                if node and str(node[0]) == 'net':
                    return ['net', aliases.get(str(node[1]), str(node[1]))]
                return [normalize_net(child) for child in node]
            return node
        result = {}
        for node in board['root']:
            if not isinstance(node, list) or not node:
                continue
            identity = value(node, 'uuid')
            if identity:
                result[identity[0]] = digest(normalize_net(node))
            if str(node[0]) == 'footprint':
                properties = {item[1]: item[2] for item in children(node, 'property')}
                reference = properties.get('Reference')
                if reference not in board['components']:
                    continue
                for raw, pad in zip(children(node, 'pad'), board['components'][reference]['pads']):
                    identity = value(raw, 'uuid')
                    if identity:
                        normalized = dict(pad, net=aliases.get(pad['net'], pad['net']))
                        result[identity[0]] = digest({'component': reference, 'pad': normalized})
        return result
    signatures = [fingerprints(board) for board in [original, candidate]]
    findings = []
    for state, board in enumerate([original, candidate]):
        groups = collections.defaultdict(dict)
        for section in ['violations', 'unconnected_items']:
            for index, finding in enumerate(board['drc'].get(section, [])):
                kind = finding.get('type', 'unknown')
                if kind not in {'shorting_items', 'clearance', 'unconnected_items', 'track_dangling', 'via_dangling'}:
                    continue
                objects = [signatures[state].get(item.get('uuid')) for item in finding.get('items', [])]
                key = tuple(sorted(objects)) if objects and all(objects) else ('unresolved', state, section, index)
                groups[kind].setdefault(key, []).append(finding)
        findings.append(groups)
    result = {}
    for kind in sorted(findings[0].keys() | findings[1].keys()):
        previous, current = findings[0][kind], findings[1][kind]
        retained, added, removed = [], [], []
        newly_reported, no_longer_reported = 0, 0
        original_objects, candidate_objects = set(signatures[0].values()), set(signatures[1].values())
        for key in sorted(previous.keys() | current.keys(), key=str):
            before_items, after_items = previous.get(key, []), current.get(key, [])
            if all(identity in original_objects for identity in key):
                retained.extend(after_items)
                newly_reported += max(0, len(after_items) - len(before_items))
            else:
                added.extend(after_items)
            if not all(identity in candidate_objects for identity in key):
                removed.extend(before_items)
            else:
                no_longer_reported += max(0, len(before_items) - len(after_items))
        result[kind] = {
            'unchanged_object_findings': len(retained), 'new_or_changed_object_findings': len(added),
            'resolved_or_changed_object_findings': len(removed),
            'newly_reported_on_unchanged_objects': newly_reported,
            'no_longer_reported_on_unchanged_objects': no_longer_reported,
            'unchanged_examples': retained[:3], 'new_or_changed_examples': added[:3],
            'resolved_or_changed_examples': removed[:3],
        }
    return result


def partitions(mapping):
    groups = collections.defaultdict(set)
    for pin, net in mapping.items():
        groups[('net', net) if net else ('unassigned', pin)].add(pin)
    return {pin: sorted(groups[('net', net) if net else ('unassigned', pin)]) for pin, net in mapping.items()}


def translated_root(root, offset):
    result = copy.deepcopy(root)
    def translate(node):
        if not isinstance(node, list) or not node:
            return
        if str(node[0]) in {'at', 'start', 'mid', 'end', 'center', 'xy', 'translate', 'aux_axis_origin', 'grid_origin'}:
            node[1] = round(node[1] + offset[0], 6)
            node[2] = round(node[2] + offset[1], 6)
            return
        for child in node:
            translate(child)
    for node in result:
        if not isinstance(node, list) or not node:
            continue
        if str(node[0]) == 'footprint':
            transform = children(node, 'transform')
            translate(transform[0] if transform else children(node, 'at')[0])
        else:
            translate(node)
    return result


def align_origin(original, candidate):
    if original['outline'].is_empty or candidate['outline'].is_empty:
        return [0, 0]
    offset = [round(original['outline'].bounds[axis] - candidate['outline'].bounds[axis], 6) for axis in [0, 1]]
    if max(map(abs, offset)) < 0.001:
        return [0, 0]
    shifted = affinity.translate(candidate['outline'], *offset)
    if original['outline'].hausdorff_distance(shifted) > 0.001:
        return [0, 0]
    candidate['root'] = translated_root(candidate['root'], offset)
    candidate['components'] = component_map(candidate['root'])
    candidate['outline'], candidate['mounts'] = mechanical(candidate['root'])
    candidate['copper'] = copper_summary(candidate['root'])
    candidate['setup'] = canonical(value(candidate['root'], 'setup'))
    for items in candidate['geometry'].values():
        for item in items:
            item['geometry'] = affinity.translate(item['geometry'], *offset)
    return offset


def compare(before, after):
    result = {'boards': {}}
    for label in ['Arm', 'Hand']:
        original, candidate = before[label], after[label]
        origin_offset = align_origin(original, candidate)
        changes = []
        for name in sorted(original['components'].keys() | candidate['components'].keys()):
            first, second = original['components'].get(name), candidate['components'].get(name)
            left = {key: value for key, value in first.items() if key != 'uuid'} if first else None
            right = {key: value for key, value in second.items() if key != 'uuid'} if second else None
            if canonical(left) != canonical(right):
                changes.append({'designator': name, 'before': first, 'after': second})
        before_partitions = partitions(original['pad_map'])
        after_partitions = partitions(candidate['pad_map'])
        original_schematic = partitions(original['schematic_map'])
        candidate_schematic = partitions(candidate['schematic_map'])
        result['boards'][label] = {
            'dependencies': candidate['dependencies'],
            'comparison_origin_offset_mm': origin_offset,
            'component_counts': [len(original['components']), len(candidate['components'])],
            'component_changes': changes,
            'outline_hausdorff_mm': original['outline'].hausdorff_distance(candidate['outline']) if not original['outline'].is_empty and not candidate['outline'].is_empty else None,
            'mounts_before': original['mounts'], 'mounts_after': candidate['mounts'],
            'source_pin_count': len(original['pad_map']), 'candidate_pin_count': len(candidate['pad_map']),
            'pin_connectivity_changes': [pin for pin in before_partitions if before_partitions[pin] != after_partitions.get(pin)],
            'schematic_connectivity_changes': [pin for pin in original_schematic if original_schematic[pin] != candidate_schematic.get(pin)],
            'schematic_mismatches': candidate['schematic_mismatches'],
            'omitted_pad_geometry': {
                state: {net: data['omitted_pad_geometry'] for net, data in board['connectivity'].items()
                        if data.get('omitted_pad_geometry')}
                for state, board in [('before', original), ('after', candidate)]},
            'copper': {net: {'before': original['copper'].get(net), 'after': candidate['copper'].get(net),
                             'connectivity_before': original['connectivity'].get(net), 'connectivity_after': candidate['connectivity'].get(net)}
                       for net in sorted(original['copper'].keys() | candidate['copper'].keys() |
                                         original['connectivity'].keys() | candidate['connectivity'].keys())},
            'drc_before': drc_summary(original['drc']), 'drc_after': drc_summary(candidate['drc']),
            'native_diagnostic_changes': diagnostic_changes(original, candidate),
            'native_rules_unchanged': original['rules'] == candidate['rules'],
            'board_setup_unchanged': original['setup'] == candidate['setup'],
            'board_general_unchanged': original['general'] == candidate['general'],
            'project_design_settings_unchanged': original['project_settings'].get('board', {}).get('design_settings') == candidate['project_settings'].get('board', {}).get('design_settings'),
        }
    return result


def render_pair(before, after, label, output, bounds=None):
    views = []
    for title, board in [('Issued', before[label]), ('Submitted', after[label])]:
        image = Image.new('RGB', (1100, 850), 'white')
        draw = ImageDraw.Draw(image)
        minimum_x, minimum_y, maximum_x, maximum_y = bounds or board['outline'].bounds
        scale = min(1000 / max(1, maximum_x - minimum_x), 730 / max(1, maximum_y - minimum_y))
        def point(pair):
            return (50 + (pair[0] - minimum_x) * scale, 65 + (pair[1] - minimum_y) * scale)
        outline = board['outline']
        for line in outline.geoms if hasattr(outline, 'geoms') else [outline]:
            draw.line([point(pair) for pair in line.coords], fill='#187238', width=3)
        for kind in ['segment', 'arc']:
            for node in children(board['root'], kind):
                geometry = LineString([value(node, 'start'), value(node, 'end')]) if kind == 'segment' else arc_geometry(node)
                color = '#c98282' if value(node, 'layer')[0] == 'F.Cu' else '#91a4cf'
                draw.line([point(pair) for pair in geometry.coords], fill=color, width=max(1, min(9, round(value(node, 'width')[0] * scale))))
        for items in board['geometry'].values():
            for item in items:
                if item['pad']:
                    color = '#986b15' if len(item['layers']) > 1 else '#bb2222' if 'F.Cu' in item['layers'] else '#2255bb'
                    paint(draw, item['geometry'], point, color, outline=True)
        for mount in board['mounts']:
            location = point(mount['position_mm'])
            drill = mount['drill']
            if drill and isinstance(drill[0], (int, float)):
                radius = drill[0] * scale / 2
                draw.ellipse([location[0] - radius, location[1] - radius, location[0] + radius, location[1] + radius], outline='black', width=2)
        for name, component in board['components'].items():
            center = component['position_mm']
            if not minimum_x - 3 <= center[0] <= maximum_x + 3 or not minimum_y - 3 <= center[1] <= maximum_y + 3:
                continue
            draw.text(point(center), name + (' B' if component['side'] == 'B.Cu' else ' T'), fill='black')
        draw.rectangle([0, 0, 1099, 45], fill='white')
        draw.text((15, 10), f'{title} {label}: saved CAD top-view projection; not a 3D collision test', fill='black')
        draw.text((15, 820), 'Red top / blue bottom / brown multilayer pads. Conductive polygons, including holes; netless pads omitted.', fill='black')
        views.append(image)
    combined = Image.new('RGB', (2200, 850), 'white')
    for index, image in enumerate(views):
        combined.paste(image, (1100 * index, 0))
    combined.save(output)
    return output


def render(before, after, directory):
    images = [render_pair(before, after, label, directory / f'{label}-overview.png') for label in ['Arm', 'Hand']]
    for label, names in [('Arm', ['J131', 'J307']), ('Hand', ['J207'])]:
        points = [component['position_mm'] for project in [before, after] for name, component in project[label]['components'].items() if name in names]
        if points:
            bounds = (min(point[0] for point in points) - 15, min(point[1] for point in points) - 10,
                      max(point[0] for point in points) + 15, max(point[1] for point in points) + 10)
            images.append(render_pair(before, after, label, directory / f'{label}-detail.png', bounds))
    return images


def paint(draw, geometry, point, color, outline=False):
    if geometry.is_empty:
        return
    if geometry.geom_type == 'Polygon':
        coordinates = [point(pair) for pair in geometry.exterior.coords]
        if outline:
            draw.line(coordinates, fill=color, width=2)
        else:
            draw.polygon(coordinates, fill=color)
        for interior in geometry.interiors:
            coordinates = [point(pair) for pair in interior.coords]
            if outline:
                draw.line(coordinates, fill=color, width=1)
            else:
                draw.polygon(coordinates, fill='white')
    elif hasattr(geometry, 'geoms'):
        for part in geometry.geoms:
            paint(draw, part, point, color, outline)


def return_corridors(original, candidate, alias):
    before_items = original['geometry'].get('PGND', [])
    after_items = candidate['geometry'].get(alias, [])
    original_pads = {item['pad']: item for item in before_items if item['pad'] and item['pad'].startswith('J')}
    candidate_pads = {item['pad']: item for item in after_items if item['pad']}
    original_kinds = {name + '.' + pad['pin']: pad['kind'] for name, component in original['components'].items() for pad in component['pads']}
    candidate_kinds = {name + '.' + pad['pin']: pad['kind'] for name, component in candidate['components'].items() for pad in component['pads']}
    selected = sorted(original_pads)[:8]
    eligible = [pin for pin in selected if pin in candidate_pads
                and original_kinds[pin] == candidate_kinds.get(pin)
                and original_pads[pin]['layers'] == candidate_pads[pin]['layers']
                and original_pads[pin]['geometry'].hausdorff_distance(candidate_pads[pin]['geometry']) < 0.001]
    through_pins = {name + '.' + pad['pin'] for name, component in original['components'].items()
                    for pad in component['pads'] if pad['kind'] == 'thru_hole'}
    layer_rows = {}
    before_edges, shared_edges = {}, {}
    for layer in ['F.Cu', 'In1.Cu', 'In2.Cu', 'B.Cu']:
        terminals = {pin: original_pads[pin]['geometry'] for pin in eligible if layer in original_pads[pin]['layers']}
        first = unary_union([item['geometry'] for item in before_items if layer in item['layers']])
        second = unary_union([item['geometry'] for item in after_items if layer in item['layers']])
        shared = first.intersection(second)
        before_cache, shared_cache = {}, {}
        rows = []
        for source, target in itertools.combinations(sorted(terminals), 2):
            before_width = corridor_width(first, terminals, source, target, before_cache)
            shared_width = corridor_width(shared, terminals, source, target, shared_cache)
            rows.append({'pins': [source, target], 'issued_width_lower_bound_mm': before_width,
                         'shared_width_lower_bound_mm': shared_width})
            for edges, width in [(before_edges, before_width), (shared_edges, shared_width)]:
                edges.setdefault((source, layer), {})[(target, layer)] = width
                edges.setdefault((target, layer), {})[(source, layer)] = width
        layer_rows[layer] = rows
    def combined(edges):
        nodes = sorted(edges)
        for source, target in itertools.combinations(nodes, 2):
            if source[0] == target[0] and source[0] in through_pins:
                edges[source][target] = edges[target][source] = 4.0
        for middle in nodes:
            for source in nodes:
                for target in nodes:
                    edges[source][target] = max(edges[source].get(target, 0),
                                                min(edges[source].get(middle, 0), edges[middle].get(target, 0)))
        return {pair: max([width for source, targets in edges.items() for target, width in targets.items()
                           if (source[0], target[0]) == pair] or [0])
                for pair in itertools.combinations(eligible, 2)}
    before_widths, shared_widths = combined(before_edges), combined(shared_edges)
    return {
        'method': 'common-metal erosion witness, with existing through-hole terminal bridges; not a load or temperature rating',
        'search_upper_bound_mm': 4, 'resolution_mm': 4 / 1024,
        'selected_terminals': selected, 'unevaluated_changed_or_missing_terminals': sorted(set(selected) - set(eligible)),
        'layers': layer_rows,
        'combined_pairs': [{'pins': list(pair), 'issued_width_lower_bound_mm': width,
                            'shared_width_lower_bound_mm': shared_widths[pair]} for pair, width in before_widths.items()],
    }


def power_evidence(before, after, directory):
    selections = {'Arm': ['BUS48_POST', 'MOTOR1_48V', 'MOTOR2_48V', 'MOTOR3_48V', 'PGND'],
                  'Hand': ['HAND_SERVO_BUS', 'PGND', 'SERVO_12_IN']}
    result, images = {}, []
    for label, names in selections.items():
        original, candidate = before[label], after[label]
        after_groups = partitions(candidate['pad_map'])
        before_groups = partitions(original['pad_map'])
        bounds = original['outline'].bounds
        minimum_x, minimum_y, maximum_x, maximum_y = bounds
        scale = min(1000 / (maximum_x - minimum_x), 730 / (maximum_y - minimum_y))
        result[label] = {}
        pins = [pin for pin, net in original['pad_map'].items() if net == 'PGND']
        alias = candidate['pad_map'].get(pins[0], 'PGND') if pins and before_groups[pins[0]] == after_groups.get(pins[0]) else 'PGND'
        result[label]['return_corridors'] = return_corridors(original, candidate, alias)
        for layer in ['F.Cu', 'In1.Cu', 'In2.Cu', 'B.Cu']:
            image = Image.new('RGB', (2200, 850), 'white')
            draw = ImageDraw.Draw(image)
            lost, added, before_copper, after_copper = [], [], [], []
            for name in names:
                pins = [pin for pin, net in original['pad_map'].items() if net == name]
                alias = name
                if pins and before_groups[pins[0]] == after_groups.get(pins[0]):
                    alias = candidate['pad_map'][pins[0]]
                first = unary_union([item['geometry'] for item in original['geometry'].get(name, []) if layer in item['layers']])
                second = unary_union([item['geometry'] for item in candidate['geometry'].get(alias, []) if layer in item['layers']])
                removed, inserted = first.difference(second), second.difference(first)
                result[label].setdefault(name, {})[layer] = {
                    'candidate_net': alias, 'before_area_mm2': first.area, 'after_area_mm2': second.area,
                    'removed_area_mm2': removed.area, 'added_area_mm2': inserted.area,
                    'removed_bounds_mm': list(removed.bounds) if not removed.is_empty else None,
                    'added_bounds_mm': list(inserted.bounds) if not inserted.is_empty else None,
                }
                before_copper.append(first)
                after_copper.append(second)
                lost.append(removed)
                added.append(inserted)
            for offset, geometries in [(0, before_copper), (1100, after_copper)]:
                def point(pair):
                    return (offset + 50 + (pair[0] - minimum_x) * scale, 65 + (pair[1] - minimum_y) * scale)
                paint(draw, unary_union(geometries), point, '#a6a6a6')
            for offset, geometries, color in [(0, lost, '#bb2222'), (1100, added, '#168330')]:
                def point(pair):
                    return (offset + 50 + (pair[0] - minimum_x) * scale, 65 + (pair[1] - minimum_y) * scale)
                for geometry in geometries:
                    paint(draw, geometry, point, color)
            draw.rectangle([0, 0, 2199, 45], fill='white')
            draw.text((15, 10), f'{label} {layer}: issued conductive copper (red removed) | submitted conductive copper (green added)', fill='black')
            draw.text((15, 820), 'Power/return nets: ' + ', '.join(names) + '. Actual filled polygons + tracks/pads/vias; not a current rating.', fill='black')
            filename = directory / f'{label}-{layer}-power.png'
            image.save(filename)
            images.append(filename)
    return result, images
