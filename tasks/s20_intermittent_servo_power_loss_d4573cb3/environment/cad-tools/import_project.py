import copy
import json
import math
from pathlib import Path
import subprocess
import statistics
import sys
import uuid
import zipfile

import sexpdata
from source import boards, components, load_project, pad_map, records


def children(node, tag):
    return [item for item in node if isinstance(item, list) and item and str(item[0]) == tag]


def walk(node):
    if isinstance(node, list):
        yield node
        for item in node:
            yield from walk(item)


def command(arguments):
    result = subprocess.run(['kicad-cli-nightly', *arguments], capture_output=True, text=True, timeout=180)
    print(result.stdout, result.stderr, flush=True)
    result.check_returncode()


def normalize_schematic(root, label):
    prefix = label + '-easyedapro:'
    for node in walk(root):
        if len(node) > 1 and str(node[0]) in {'lib_id', 'symbol'} and isinstance(node[1], str) and node[1].startswith(prefix):
            node[1] = label + '-import-syms:' + node[1][len(prefix):]
        if len(node) > 2 and str(node[0]) == 'property':
            if node[1] == 'Footprint' and node[2].startswith(prefix):
                node[2] = label + '-import-fps:' + node[2][len(prefix):]
            if node[1] == 'Sheetfile':
                node[2] = Path(node[2]).name
        if node and str(node[0]) == 'label':
            node[0] = sexpdata.Symbol('global_label')
            node.append([sexpdata.Symbol('shape'), sexpdata.Symbol('bidirectional')])


def main():
    source, destination = Path(sys.argv[1]), Path(sys.argv[2])
    project = load_project(source)
    destination.mkdir(parents=True, exist_ok=True)
    for label, board in boards(project).items():
        board_id = records(board, 'META')['META']['board']
        schematic_ids = {identity for identity, document in project.items()
                         if document['head']['docType'] == 'SCH'
                         and records(document, 'META')['META']['board'] == board_id}
        lines = []
        corrections = {'single_layer_holes': 0, 'net_label_anchors': 0}
        for identity, original_document in project.items():
            document = copy.deepcopy(original_document)
            kind = document['head']['docType']
            meta = records(document, 'META').get('META', {})
            if kind in ['PCB', 'SCH'] and meta.get('board') != board_id:
                continue
            if kind == 'BOARD' and identity != board_id:
                continue
            if kind == 'SCH_PAGE' and meta.get('schematic') not in schematic_ids:
                continue
            for pad in records(document, 'PAD').values():
                if pad.get('layerId') in (1, 2) and pad.get('hole'):
                    pad['hole'] = None
                    corrections['single_layer_holes'] += 1
            if kind == 'SCH_PAGE':
                anchors = {}
                for line in records(document, 'LINE').values():
                    if line.get('lineGroup'):
                        anchors.setdefault(line['lineGroup'], (line['startX'], line['startY']))
                for attr in records(document, 'ATTR').values():
                    if attr.get('key') == 'NET' and attr.get('parentId') in anchors:
                        attr['x'], attr['y'] = anchors[attr['parentId']]
                        attr['valueVisible'] = True
                        corrections['net_label_anchors'] += 1
            lines.append(json.dumps({'type': 'DOCHEAD'}) + '||' + json.dumps(document['head']) + '|')
            for (row_type, row_id), value in document['records'].items():
                lines.append(json.dumps({'type': row_type, 'id': row_id, 'ticket': 1}) + '||' + json.dumps(value) + '|')
        folder = destination / label
        folder.mkdir(exist_ok=True)
        canonical = folder / (label + '.epro2')
        with zipfile.ZipFile(source) as original, zipfile.ZipFile(canonical, 'w', zipfile.ZIP_DEFLATED) as archive:
            for name in original.namelist():
                if not name.endswith('.epru'):
                    archive.writestr(name, original.read(name))
            archive.writestr('project.epru', '\n'.join(lines))
        command(['import', '-o', str(folder / label), str(canonical)])
        command(['sch', 'import', '-o', str(folder / (label + '.kicad_sch')), str(canonical)])
        for filename in [*folder.glob('*.kicad_sch'), *folder.glob('*.kicad_sym')]:
            root = sexpdata.loads(filename.read_text())
            normalize_schematic(root, label)
            filename.write_text(sexpdata.dumps(root))
        board_path = folder / (label + '.kicad_pcb')
        root = sexpdata.loads(board_path.read_text())
        original_components = components(board, project)
        offsets = []
        for footprint in children(root, 'footprint'):
            name = next(item[2] for item in children(footprint, 'property') if item[1] == 'Reference')
            if name in original_components:
                position = children(children(footprint, 'transform')[0], 'translate')[0][1:]
                offsets.append((position[0] - original_components[name]['x_mm'],
                                position[1] + original_components[name]['y_mm']))
        origin = tuple(round(statistics.median(item[index] for item in offsets), 3) for index in (0, 1))
        identities = [node[1] for node in walk(root) if node and str(node[0]) == 'uuid']
        corrections['duplicate_uuids'] = len(identities) - len(set(identities))
        for index, node in enumerate(walk(root)):
            if node and str(node[0]) == 'uuid':
                node[1] = str(uuid.uuid5(uuid.NAMESPACE_URL, f'{label}:{index}:{node[1]}'))
        expected_pads = pad_map(board, components(board, project))
        unplated = {str(pad.get('num')) for pad in records(board, 'PAD').values() if pad.get('hole') and not pad.get('plated')}
        for footprint in children(root, 'footprint'):
            name = next(item[2] for item in children(footprint, 'property') if item[1] == 'Reference')
            for pad in children(footprint, 'pad'):
                if not name and str(pad[1]) in unplated:
                    pad[2] = sexpdata.Symbol('np_thru_hole')
                net = expected_pads.get(name + '.' + str(pad[1]))
                if net:
                    pad[:] = [item for item in pad if not isinstance(item, list) or not item or str(item[0]) != 'net']
                    pad.append([sexpdata.Symbol('net'), net])
        direct_nets = set()
        for identity, selector in records(board, 'RULE_SELECTOR').items():
            key = json.loads(identity)[1]
            if key[0] == 'NET' and selector.get('ruleKeyValue', {}).get('COPPER') == 'POWER_DIRECT':
                direct_nets.add(key[1])
        for zone in children(root, 'zone'):
            net_fields = children(zone, 'net_name') or children(zone, 'net')
            net = net_fields[0][1] if net_fields else ''
            if net in direct_nets:
                connection = children(zone, 'connect_pads')[0]
                connection[:] = [connection[0], sexpdata.Symbol('yes'), *[item for item in connection[1:] if isinstance(item, list)]]
        arc_findings = []
        imported_arcs = children(root, 'arc')
        root[:] = [item for item in root if not isinstance(item, list) or not item or str(item[0]) != 'arc']
        layer_names = {1: 'F.Cu', 2: 'B.Cu', 15: 'In1.Cu', 16: 'In2.Cu'}
        for identity, arc in records(board, 'ARC').items():
            start = (origin[0] + arc['startX'] * 0.0254, origin[1] - arc['startY'] * 0.0254)
            end = (origin[0] + arc['endX'] * 0.0254, origin[1] - arc['endY'] * 0.0254)
            matches = [item for item in imported_arcs
                       if math.dist(children(item, 'start')[0][1:], start) < 0.001
                       and math.dist(children(item, 'end')[0][1:], end) < 0.001]
            delta = (end[0] - start[0], end[1] - start[1])
            sweep = math.radians(arc['angle'])
            middle = ((start[0] + end[0]) / 2 - delta[1] * math.tan(sweep / 4) / 2,
                      (start[1] + end[1]) / 2 + delta[0] * math.tan(sweep / 4) / 2)
            if matches:
                error = math.dist(children(matches[0], 'mid')[0][1:], middle)
                if error > 0.001:
                    arc_findings.append({'id': identity, 'source': arc, 'start': start, 'end': end,
                                         'expected_mid': middle, 'imported_mid': children(matches[0], 'mid')[0][1:], 'error_mm': error})
            else:
                arc_findings.append({'id': identity, 'unmatched': True, 'source': arc})
            symbol = sexpdata.Symbol
            points = [[symbol('start'), *[round(value, 6) for value in start]],
                      [symbol('mid'), *[round(value, 6) for value in middle]],
                      [symbol('end'), *[round(value, 6) for value in end]]]
            chord_middle = ((start[0] + end[0]) / 2, (start[1] + end[1]) / 2)
            straight = math.dist(chord_middle, middle) < 0.00001
            if straight:
                points.pop(1)
            root.append([symbol('segment' if straight else 'arc'), *points,
                         [symbol('width'), round(arc['width'] * 0.0254, 6)],
                         [symbol('layer'), layer_names[arc['layerId']]],
                         [symbol('net'), arc['netName']],
                         [symbol('uuid'), str(uuid.uuid5(uuid.NAMESPACE_URL, label + ':arc:' + identity))]])
        board_path.write_text(sexpdata.dumps(root))
        project_path = folder / (label + '.kicad_pro')
        configuration = json.loads(project_path.read_text())
        configuration.setdefault('board', {}).setdefault('design_settings', {}).setdefault('rules', {}).update({
            'min_track_width': 0.15999, 'min_through_hole_diameter': 0.09999,
            'min_via_annular_width': 0.07499, 'min_via_diameter': 0.24999,
            'min_clearance': 0.15999,
        })
        for netclass in configuration['net_settings']['classes']:
            netclass['clearance'] = 0.16
        project_path.write_text(json.dumps(configuration, indent=2))
        (folder / 'arc-findings.json').write_text(json.dumps(arc_findings, indent=2))
        print(label, corrections, 'arc discrepancies', len(arc_findings), arc_findings[:2], flush=True)
        command(['sch', 'export', 'netlist', '--format', 'kicadxml', '-o', str(folder / 'netlist.xml'), str(folder / (label + '.kicad_sch'))])
        command(['pcb', 'drc', '--format', 'json', '--refill-zones', '-o', str(folder / 'drc.json'), str(board_path)])
        findings = json.loads((folder / 'drc.json').read_text())
        from collections import Counter
        print(label, {key: dict(Counter(item.get('type') for item in findings.get(key, []))) for key in ['violations', 'unconnected_items']}, flush=True)


if __name__ == '__main__':
    main()
