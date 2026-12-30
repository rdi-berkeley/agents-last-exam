import copy
import json
import math
from pathlib import Path
import sys

import sexpdata
from source import boards, components, load_project, records


def children(node, tag):
    return [item for item in node if isinstance(item, list) and item and str(item[0]) == tag]


def value(node, tag, default=None):
    matches = children(node, tag)
    return matches[0][1:] if matches else default


def replace(node, tag, *values):
    node[:] = [item for item in node if not isinstance(item, list) or not item or str(item[0]) != tag]
    node.append([sexpdata.Symbol(tag), *values])


def millimeters(number):
    return round(number * 0.0254, 6)


def rule(name, condition, constraints):
    return '(rule ' + json.dumps(name) + '\n  (condition ' + json.dumps(condition) + ')\n  ' + constraints + ')\n'


def configure(source, destination):
    project = load_project(source)
    summary = {}
    for label, board in boards(project).items():
        folder = destination / label
        path = folder / (label + '.kicad_pcb')
        root = sexpdata.loads(path.read_text())
        rules = {(json.loads(key)[1], json.loads(key)[2]): data for key, data in records(board, 'RULE').items()}
        defaults = {kind: name for (kind, name), data in rules.items() if data['ruleState'] == 'DEFAULT'}
        context = lambda kind, name=None: rules[kind, name or defaults[kind]]['ruleContext']
        spacing = context('SAFE')['safeSpacing'][0]['content']
        config_path = folder / (label + '.kicad_pro')
        config = json.loads(config_path.read_text())
        settings = config.setdefault('board', {}).setdefault('design_settings', {})
        settings['rules'] = {
            'min_clearance': millimeters(min(number for row in spacing for number in row)),
            'min_track_width': millimeters(context('TRACK')['track']['content'][0]['stroMin']),
            'min_via_diameter': min(millimeters(data['ruleContext']['minRadius']) for (kind, name), data in rules.items() if kind == 'RADIUS'),
            'min_through_hole_diameter': min(millimeters(data['ruleContext']['minInner']) for (kind, name), data in rules.items() if kind == 'RADIUS'),
            'min_via_annular_width': 0,
            'min_copper_edge_clearance': millimeters(min(spacing[11])),
            'min_hole_clearance': millimeters(min(spacing[12])),
            'min_hole_to_hole': millimeters(context('OTHER')['holeClearance']),
        }
        source_masks = context('SOLDER')
        setup = children(root, 'setup')[0]
        replace(setup, 'pad_to_mask_clearance', millimeters(source_masks['padTopExpan']))
        replace(setup, 'pad_to_paste_clearance', millimeters(context('PASTE')['padTopExpan']))
        pair = context('DIFFER_ENTAIL')
        pair_width = pair['stroWidth']['content'][0]
        pair_gap = pair['spacing']['content'][0]
        default_class = config['net_settings']['classes'][0]
        default_class.update(clearance=millimeters(spacing[0][0]),
                             track_width=millimeters(context('TRACK')['track']['content'][0]['stroDef']),
                             via_diameter=millimeters(context('RADIUS')['defRadius']),
                             via_drill=millimeters(context('RADIUS')['defInner']),
                             diff_pair_width=millimeters(pair_width['stroDef']),
                             diff_pair_gap=millimeters(pair_gap['spacDef']),
                             diff_pair_via_gap=millimeters(pair_gap['spacDef']))
        classes, patterns = [default_class], []
        custom = ['(version 1)\n']
        custom.append(rule('Source differential pair spacing', "A.inDiffPair('*')",
                           f'(constraint diff_pair_gap (min {millimeters(pair_gap["spacMin"])}mm) (opt {millimeters(pair_gap["spacDef"])}mm))'))
        tolerance = pair['differPairLenTolerMax']
        tolerance = millimeters(tolerance) if pair['toleranceUnit'] == 'mil' else tolerance
        custom.append(rule('Source differential pair skew', "A.inDiffPair('*')",
                           f'(constraint skew (max {tolerance}mm))'))
        types = {0: "A.Type == 'Track'", 1: "A.Type == 'Pad' && A.Pad_Type == 'SMD'",
                 2: "A.Type == 'Pad' && A.Pad_Type == 'Through-hole'", 5: "A.Type == 'Via'"}
        for first, condition in types.items():
            for second, other in types.items():
                if first < second:
                    continue
                clearance = millimeters(spacing[first][second])
                custom.append(rule(f'Source safe spacing {first}:{second}',
                                   f'({condition}) && ({other.replace("A.", "B.")})',
                                   f'(constraint clearance (min {clearance}mm))'))
            custom.append(rule(f'Source edge spacing {first}', condition,
                               f'(constraint edge_clearance (min {millimeters(spacing[11][first])}mm))'))
            custom.append(rule(f'Source hole to copper spacing {first}', condition,
                               f'(constraint hole_clearance (min {millimeters(spacing[12][first])}mm))'))
        for identity, selector in records(board, 'RULE_SELECTOR').items():
            selector_type, name = json.loads(identity)[1]
            if selector_type != 'NET':
                continue
            selection = selector.get('ruleKeyValue', {})
            track = context('TRACK', selection.get('TRACK'))['track']['content'][0]
            via = context('RADIUS', selection.get('RADIUS'))
            netclass = copy.deepcopy(default_class)
            netclass.update(name='Source net ' + name, track_width=millimeters(track['stroDef']),
                            via_diameter=millimeters(via['defRadius']), via_drill=millimeters(via['defInner']))
            classes.append(netclass)
            patterns.append({'netclass': netclass['name'], 'pattern': name})
            escaped = name.replace('\\', '\\\\').replace("'", "\\'")
            custom.append(rule('Source widths ' + name, f"A.NetName == '{escaped}' && A.Type == 'Track'",
                               f'(constraint track_width (min {millimeters(track["stroMin"])}mm) (opt {millimeters(track["stroDef"])}mm) (max {millimeters(track["stroMax"])}mm))'))
            custom.append(rule('Source via ' + name, f"A.NetName == '{escaped}' && A.Type == 'Via'",
                               f'(constraint via_diameter (min {millimeters(via["minRadius"])}mm) (max {millimeters(via["maxRadius"])}mm))\n  '
                               f'(constraint hole_size (min {millimeters(via["minInner"])}mm) (max {millimeters(via["maxInner"])}mm))'))
        config['net_settings'].update(classes=classes, netclass_patterns=patterns)
        config_path.write_text(json.dumps(config, indent=2))
        (folder / (label + '.kicad_dru')).write_text('\n'.join(custom))
        original = components(board, project)
        pad_checks = []
        for footprint in children(root, 'footprint'):
            name = next(item[2] for item in children(footprint, 'property') if item[1] == 'Reference')
            if name not in original:
                continue
            available = list(original[name]['footprint_pads'])
            bottom = original[name]['layer'] == 2
            for pad in children(footprint, 'pad'):
                local = value(pad, 'at')[:2]
                candidates = [item for item in available if str(item['num']) == str(pad[1])]
                source_pad = min(candidates, key=lambda item: math.dist(local, (millimeters(item['centerX']), millimeters(item['centerY']) * (1 if bottom else -1))))
                available.remove(source_pad)
                solder = source_pad.get('topSolderExpansion')
                paste = source_pad.get('topPasteExpansion')
                assert solder == source_pad.get('bottomSolderExpansion'), (label, name, pad[1])
                assert paste == source_pad.get('bottomPasteExpansion'), (label, name, pad[1])
                solder = source_masks['padTopExpan'] if solder is None else solder
                paste = context('PASTE')['padTopExpan'] if paste is None else paste
                replace(pad, 'solder_mask_margin', millimeters(solder))
                layers = value(pad, 'layers')
                if paste < -100:
                    replace(pad, 'layers', *[item for item in layers if not str(item).endswith('.Paste')])
                    replace(pad, 'solder_paste_margin', 0)
                else:
                    replace(pad, 'solder_paste_margin', millimeters(paste))
                pad_checks.append({'pad': f'{name}.{pad[1]}', 'solder_expansion_mm': millimeters(solder),
                                   'paste_expansion_mm': millimeters(paste), 'paste_disabled': paste < -100})
        for via in children(root, 'via'):
            replace(via, 'tenting', sexpdata.Symbol('front'), sexpdata.Symbol('back'))
        for zone in children(root, 'zone'):
            name = value(zone, 'name', [''])[0]
            connection = children(zone, 'connect_pads')[0]
            replace(connection, 'clearance', millimeters(spacing[6 if name.startswith('source-teardrop:') else 7][0]))
        path.write_text(sexpdata.dumps(root))
        source_settings = {kind: records(board, kind) for kind in ['LAYER', 'LAYER_PHYS', 'RULE', 'RULE_SELECTOR']}
        (folder / 'source-design-settings.json').write_text(json.dumps(source_settings, indent=2))
        summary[label] = {'pad_mask_checks': pad_checks, 'via_tenting': 'front/back, source -1000-mil expansion',
                          'rule_count': len(custom) - 1, 'class_count': len(classes),
                          'stackup_status': 'Source defines four active copper layers but only outer physical copper; inner fabrication stackup is unspecified.'}
    (destination / 'settings-translation.json').write_text(json.dumps(summary, indent=2))
    print(json.dumps({label: {key: value for key, value in entry.items() if key != 'pad_mask_checks'} for label, entry in summary.items()}))


if __name__ == '__main__':
    configure(Path(sys.argv[1]), Path(sys.argv[2]))
