import json
import re
from pathlib import Path

from artifacts import audit_bom, read_bom, read_gerbers, read_png
from contracts import BLOCKS, DELIVERABLES, HARDWARE, PROJECT, WEIGHTS, graph_errors, partition, pin_table, read_text, tel_netlist
from geometry import copper_audit, copper_shapes
from footprints import load_package_library, package_basis
from inspection import circuit_audit, deduction_score, footprint_findings, layout_facts, outline_facts, owned_capacitor_bom_issues, via_findings, width_findings, specified_component_findings
from native import MIL, board_facts, read_native, schematic_facts
from outline import board_outline
from preparation import Preparation, zero_effects
from render import drill_measurements, render_board, render_production, manufacturing_findings
from rules import rule_findings


LAYOUT_CRITERIA = ('power', 'ground', 'sensitive_routing', 'placement', 'silkscreen', 'mounting',
                   'crystal', 'contact_isolation', 'test_access')


def excerpt(text, maximum=48000):
    if len(text) <= maximum:
        return text
    blocks = re.split(r'(?m)(?=^#{1,3} )', text)
    selected = [block[:maximum//max(1, min(20, len(blocks)))] for block in blocks[:20]]
    return '\n'.join(selected)[:maximum] + '\n[Deterministic heading-based evidence selection; additional text not needed for the listed requirements.]'


def mounting_findings(layout):
    holes, bounds = layout['holes'], layout['bounds_mm']
    center = [(bounds[0]+bounds[2])/2, (bounds[1]+bounds[3])/2]
    corners = {(hole['center_mm'][0] > center[0], hole['center_mm'][1] > center[1]) for hole in holes}
    errors = ['missing corner mounting position'] * (4-len(corners))
    errors += ['hole cuts copper/traces'] * sum(hole['cuts_copper'] for hole in holes)
    return errors


def geometry_findings(board, layout):
    issues = []
    dimensions = sorted(layout['dimensions_mm'])
    if any(abs(actual-expected) > 0.02 + 1e-9 for actual, expected in zip(dimensions, sorted([98.806, 93.980]))):
        issues.append('board dimensions differ')
    if layout['outline_findings']:
        issues.append('invalid or unclosed board outline')
    elif layout['rounded_outline_deviation_mm'] is None or layout['rounded_outline_deviation_mm'] > 0.02 + 1e-9:
        issues.append('outline is not the specified rounded rectangle')
    holes = layout['holes']
    # Separate auxiliary mechanical holes from the four corner cutouts.
    if len(holes) > 4:
        left, bottom, right, top = layout['bounds_mm']
        holes = [min(holes, key=lambda h: (h['center_mm'][0]-x)**2 + (h['center_mm'][1]-y)**2)
                 for x in (left, right) for y in (bottom, top)]
    if any(abs(hole['diameter_mm']-3.5) > 0.02 + 1e-9 for hole in holes):
        issues.append('mounting cutout diameter differs')
    elif any(hole['circle_deviation_mm'] > 0.02 + 1e-9 for hole in holes):
        issues.append('mounting cutout is not circular')
    thickness = sum(float(item.get('thickness') or 0) for item in board['stackup'].values())*MIL
    if abs(thickness - 1.6) > 0.03:
        issues.append('board stack thickness differs from 1.6 mm')
    return issues


def prepare(output, reference, staging):
    output, reference, staging = Path(output), Path(reference), Path(staging)
    staging.mkdir(parents=True, exist_ok=True)
    expected_table = pin_table(read_text(reference/'pin_def.txt'))
    expected_pins = {pin: item['net'] for pin, item in expected_table.items()}
    expected_native = read_native(reference/PROJECT)
    expected_board, expected_schematic = board_facts(expected_native), schematic_facts(expected_native)
    package_library = load_package_library(expected_board)
    expected_gerbers = read_gerbers(reference/'Gerber.zip')
    if expected_gerbers['problems']:
        raise RuntimeError('Unreadable reference manufacturing assets: ' + '; '.join(expected_gerbers['problems']))
    facts = {'file_errors': {}, 'missing': [], 'ownership': 'Each root defect is charged to its circuit/layout owner only; the critical gate supersedes all hardware deductions.',
             'public_issues': [], 'export_consistency_issues': [], 'pin_document_errors': [],
             'pin_document_available': False, 'rule_export_errors': [], 'requirement_excerpt': ''}
    scores = dict.fromkeys([*WEIGHTS, 'specified_design', 'check_evidence'], 0.0)
    steps = Preparation(facts)
    readers = {PROJECT: read_native, 'Gerber.zip': read_gerbers, 'Netlist_Schematic1.tel': lambda path: tel_netlist(read_text(path)),
               'BOM_Board1_Schematic1.xlsx': read_bom, 'pin_def.txt': lambda path: pin_table(read_text(path)),
               'requirement.md': read_text, 'Config_DRC_Custom_PCB.json': lambda path: json.loads(read_text(path)),
               'ERC.png': read_png, 'DRC.png': read_png}
    read_effects = {PROJECT: zero_effects('source', *HARDWARE, 'specified_design'),
                    'BOM_Board1_Schematic1.xlsx': zero_effects('bom'),
                    'Netlist_Schematic1.tel': {'exports': 2/3}, 'Gerber.zip': {'exports': 2/3},
                    'pin_def.txt': {'documents': 0.5}, 'requirement.md': zero_effects('documents'),
                    'Config_DRC_Custom_PCB.json': {'check_evidence': 2/3},
                    'ERC.png': {'check_evidence': 2/3}, 'DRC.png': {'check_evidence': 2/3}}
    loaded = {}
    for name in DELIVERABLES:
        present = not (output/name).is_symlink() and (output/name).is_file()
        if (output/name).is_symlink():
            facts['file_errors'][name] = 'Required file is a symbolic link'
        if not present:
            facts['missing'].append(name)
        value = steps.run('read:'+name, lambda name=name: readers[name](output/name), read_effects.get(name), available=present)
        if steps.ok('read:'+name):
            loaded[name] = value
        elif present:
            record = facts['preparation_steps']['read:'+name]
            facts['file_errors'][name] = record['exception_type'] + ': ' + record['message']
    ready = len(facts['missing']) != len(DELIVERABLES)
    board = steps.run('board', lambda: board_facts(loaded[PROJECT]),
                      zero_effects('source', *LAYOUT_CRITERIA, 'widths', 'vias', 'net_consistency', 'specified_design'), ('read:'+PROJECT,))
    schematic = steps.run('schematic', lambda: schematic_facts(loaded[PROJECT]),
                          zero_effects('source', 'sensor', 'relays', 'lcd', 'keys', 'buzzer', 'net_consistency', 'specified_design'), ('read:'+PROJECT,))
    source_ready = steps.ok('board') and steps.ok('schematic')
    if schematic is not None:
        facts['schematic_page_uuids'] = schematic['page_uuids']
    scores['source'] = float(source_ready)
    if source_ready and (not board['pads'] or not board['components'] or not schematic['components']):
        facts['empty_design'] = True
        steps.caps.update(zero_effects(*HARDWARE, 'specified_design'))

    def bom_check():
        items, problems = loaded['BOM_Board1_Schematic1.xlsx']
        facts['bom_rows'] = {name: {'description': row['Comment'], 'value': row['Value'], 'footprint': row['Footprint'],
                                  'manufacturer_part': row['Manufacturer Part'], 'supplier_part': row['Supplier Part']}
                            for name, row in items.items()}
        facts['bom'] = audit_bom(items, (board or expected_board)['components'], problems)
        scores['bom'] = max(0, 2-len(set(facts['bom'])))/2
    steps.run('bom', bom_check, zero_effects('bom'), ('read:BOM_Board1_Schematic1.xlsx',))

    facts['export_parts'] = {'tel': False, 'gerber': False}
    def export_check():
        errors = []
        if 'Netlist_Schematic1.tel' not in loaded:
            errors.append('missing/unreadable named TEL netlist')
        if 'Gerber.zip' not in loaded:
            errors += ['missing/unreadable named manufacturing ZIP', 'no complete layer set']
        else:
            errors += loaded['Gerber.zip']['problems']
        facts['exports'] = errors
        facts['export_parts'] = {
            'tel': 'Netlist_Schematic1.tel' in loaded,
            'gerber': 'Gerber.zip' in loaded and not loaded['Gerber.zip']['problems'],
        }
    steps.run('exports', export_check, zero_effects('exports'))
    description = steps.run('requirement_excerpt', lambda: excerpt(loaded['requirement.md']), zero_effects('documents'), ('read:requirement.md',))
    if description is not None:
        facts['requirement_excerpt'] = description

    def pin_check():
        actual = {pin: item['net'] for pin, item in loaded['pin_def.txt'].items()}
        target = schematic['pins'] if schematic else expected_pins
        facts['pin_document_available'] = True
        facts['pin_document_errors'] = graph_errors(actual, target, set(BLOCKS['specified_design']).union(*BLOCKS.values()))
        facts['pin_document_missing_rows'] = sorted(set(expected_pins)-set(actual))
        facts['pin_document_errors'] += [{'pin': pin, 'problem': 'missing row'} for pin in facts['pin_document_missing_rows']]
    steps.run('pin_document', pin_check, {'documents': 0.5}, ('read:pin_def.txt',))
    rules = steps.run('rules', lambda: rule_findings(loaded.get('Config_DRC_Custom_PCB.json'), board), {'check_evidence': 2/3})
    facts['rule_export_errors'] = rules if rules is not None else ['rule inspection failed; see failed_checks']
    images = []
    for name in ('ERC.png', 'DRC.png'):
        def screenshot(name=name):
            image = loaded[name]
            image.thumbnail((2200, 1800))
            path = staging/name
            image.save(path)
            return path
        path = steps.run('screenshot:'+name, screenshot, {'check_evidence': 2/3}, ('read:'+name,))
        if path is not None:
            images.append(path)

    circuit = steps.run('circuit', lambda: circuit_audit(schematic, board, expected_schematic, expected_pins),
                        zero_effects('sensor', 'lcd', 'keys', 'buzzer', 'relays', 'specified_design', 'contact_isolation'), ('schematic',))
    if circuit is not None:
        facts['circuit_issues'] = circuit
        for name in ('sensor', 'lcd', 'keys', 'buzzer'):
            scores[name] = deduction_score(circuit[name])
        facts['public_issues'] += circuit['specified_design']

    findings = steps.run('specified_components', lambda: specified_component_findings(board, schematic), zero_effects('specified_design'), ('board', 'schematic'))
    if findings is not None:
        facts['specified_component_findings'] = findings
        value_owners = {issue.get('component') for issues in (circuit or {}).values()
                        for issue in issues if issue.get('problem') == 'value'}
        facts['public_issues'] += [issue for issue in findings if not (
            isinstance(issue, dict) and issue.get('quantity') == 'capacitance' and issue['component'] in value_owners)]

    def defect_ownership():
        owners = {issue.get('component') or issue.get('pin', '').split('.')[0]
                  for issues in (circuit or {}).values() for issue in issues if isinstance(issue, dict)}
        if 'bom' in facts:
            owned_quantities = owned_capacitor_bom_issues(facts['public_issues'], facts.get('bom_rows', {}), schematic)
            facts['bom_issues_owned_by_native_capacitor_findings'] = sorted(set(facts['bom']) & owned_quantities)
            facts['bom'] = [issue for issue in facts['bom'] if issue.split(':')[0] not in owners]
            facts['bom'] = [issue for issue in facts['bom'] if issue not in owned_quantities]
            scores['bom'] = max(0, 2-len(set(facts['bom'])))/2
        facts['pin_document_errors'] = [issue for issue in facts['pin_document_errors'] if issue['pin'].split('.')[0] not in owners]
        return owners
    circuit_owners = steps.run('defect_ownership', defect_ownership, zero_effects('bom', 'documents', 'net_consistency'))
    circuit_owners = circuit_owners or set()

    def relay_check():
        channels = []
        for relay, transistor, resistor in [('RELAY1','Q1','R4'), ('RELAY2','Q3','R7'), ('RELAY3','Q4','R9'), ('RELAY4','Q5','R11')]:
            if not {relay, transistor, resistor} <= set(schematic['components']):
                continue
            part = schematic['components'][relay]['properties'].get('Manufacturer Part', '')
            if re.search(r'(?:[/\-]0(?:12|24)|(?:12|24)\s*V)', str(part), re.IGNORECASE):
                circuit['relays'].append({'component': relay, 'problem': 'selected coil incompatible with nominal 5V'})
            else:
                channels.append(relay)
        facts['nominal_relay_channels'] = channels
        scores['relays'] = deduction_score(circuit['relays'], cap=3) if channels else 0.0
    steps.run('relays', relay_check, zero_effects('relays'), ('circuit',))
    for step, function, key, identifier in [('widths', width_findings, 'width_issues', 'net'), ('vias', via_findings, 'via_issues', 'via')]:
        def dimensional_check(step=step, function=function, key=key, identifier=identifier):
            findings = function(board)
            facts[key] = findings
            scores[step] = max(0, 5-len({item[identifier] for item in findings}))/5
        steps.run(step, dimensional_check, zero_effects(step), ('board',))
    facts['footprint_basis'] = package_basis(package_library)
    findings = steps.run('footprints', lambda: footprint_findings(board, expected_board, package_library), zero_effects('footprints'), ('board',))
    if findings is not None:
        facts['footprint_issues'] = findings

    def part_facts():
        return {name: {'part': part['properties'].get('Manufacturer Part'), 'value': part['properties'].get('Value'),
                       'footprint': part['footprint_name'], 'supplier_part': part['properties'].get('Supplier Part'),
                       'voltage_rating': part['properties'].get('Voltage Rating'), 'catalog_name': part['properties'].get('LCSC Part Name')}
                for name, part in board['components'].items()}
    parts = steps.run('selected_parts', part_facts, zero_effects('footprints', 'bom', 'specified_design'), ('board',))
    if parts is not None:
        facts['selected_parts'] = parts

    def net_check():
        issues = graph_errors(board['pins'], schematic['pins'], set(schematic['components']))
        facts['net_consistency'] = [issue for issue in issues if issue['pin'].split('.')[0] not in circuit_owners]
        scores['net_consistency'] = deduction_score(facts['net_consistency'])
    steps.run('net_consistency', net_check, zero_effects('net_consistency'), ('board', 'schematic'))
    steps.run('outline', lambda: board_outline(board), zero_effects('mounting', 'specified_design'), ('board',))
    shapes = steps.run('copper_shapes', lambda: copper_shapes(board), zero_effects(*LAYOUT_CRITERIA), ('board',))
    audited = steps.run('copper_audit', lambda: copper_audit(board, shapes), zero_effects('ground', 'power', 'contact_isolation'), ('copper_shapes',))
    copper = audited[0] if audited is not None else {'unavailable': 'See preparation_steps.copper_audit'}
    layout = steps.run('layout', lambda: layout_facts(board, copper, shapes, include_outline=False),
                       zero_effects('power', 'sensitive_routing', 'placement', 'silkscreen', 'crystal', 'test_access', 'specified_design'), ('board',))
    if layout is not None:
        facts['layout'] = layout
    outline_layout = steps.run('outline_measurement', lambda: outline_facts(board, shapes), zero_effects('mounting', 'specified_design'), ('outline', 'copper_shapes'))
    if outline_layout is not None:
        facts.setdefault('layout', {}).update(outline_layout)
    critical = bool(audited is not None and (copper['opens'] or copper['clearance_violations']))

    def erc_check():
        facts['power_rail_short'] = bool(schematic['pins'].get('U1.40')) and schematic['pins'].get('U1.40') == schematic['pins'].get('U1.20')
        facts['erc'] = {key: schematic[key] for key in ('floating', 'flagged_connected', 'merged_net_labels')}
        facts['schematic_pin_partition_matches_public_input'] = partition(schematic['pins']) == partition(expected_pins)
        facts['missing_components'] = sorted(set(expected_schematic['components'])-set(schematic['components']))
        return bool(schematic['floating'] or schematic['flagged_connected'] or facts['power_rail_short'])
    erc_critical = steps.run('erc', erc_check, zero_effects('specified_design'), ('schematic',))
    critical = critical or bool(erc_critical)
    facts['critical_geometry_or_erc'] = critical
    mounting = steps.run('mounting', lambda: mounting_findings(outline_layout), zero_effects('mounting'), ('outline_measurement',))
    if mounting is not None:
        facts['mounting_issues'] = mounting
    findings = steps.run('public_geometry', lambda: geometry_findings(board, outline_layout), zero_effects('mounting', 'specified_design'), ('outline_measurement',))
    if findings is not None:
        facts['public_issues'] += findings
        facts.setdefault('mounting_issues', []).extend(findings)
        facts['stackup'] = board['stackup']
    if mounting is not None:
        scores['mounting'] = max(0, 5-len(facts['mounting_issues']))/5

    def tel_check():
        tel = loaded['Netlist_Schematic1.tel']
        findings = []
        if partition(tel['pins']) != partition(schematic['pins']):
            findings.append('TEL endpoint partition differs from native schematic')
        if set(tel['components']) != set(schematic['components']):
            findings.append('TEL component coverage differs from native schematic')
        facts['export_consistency_issues'] += findings
        facts['export_parts']['tel'] = not findings
        facts['tel_summary'] = {'components': len(tel['components']), 'connected_endpoints': len(tel['pins']),
                                'networks': len(partition(tel['pins']))}
    steps.run('tel_consistency', tel_check, {'exports': 2/3} if schematic is not None else {}, ('read:Netlist_Schematic1.tel', 'schematic'))
    if facts['preparation_steps']['tel_consistency']['status'] == 'failed':
        facts['export_parts']['tel'] = False
    drill_facts = steps.run('drills', lambda: drill_measurements(loaded['Gerber.zip']), zero_effects('specified_design'), ('read:Gerber.zip',))
    if drill_facts is not None:
        facts['manufacturing_drills'] = drill_facts
    findings = steps.run('manufacturing', lambda: manufacturing_findings(board, loaded['Gerber.zip'], shapes),
                         {'exports': 2/3} if shapes is not None and steps.ok('outline') else {},
                         ('board', 'outline', 'copper_shapes', 'read:Gerber.zip'))
    if findings is not None:
        facts['export_consistency_issues'] += findings
    if findings or facts['preparation_steps']['manufacturing']['status'] == 'failed':
        facts['export_parts']['gerber'] = False
    for step, function, effects, dependencies in [
        ('render_native', lambda: render_board(board, shapes, staging, outline_available=steps.ok('outline')),
         zero_effects('power', 'ground', 'sensitive_routing', 'placement', 'crystal', 'contact_isolation'), ('copper_shapes',)),
        ('render_production', lambda: render_production(loaded['Gerber.zip'], staging), zero_effects('silkscreen', 'test_access', 'specified_design'), ('read:Gerber.zip',))]:
        paths = steps.run(step, function, effects, dependencies)
        if paths is not None:
            images += paths
    if ready:
        reference_staging = staging/'reference'
        reference_staging.mkdir(exist_ok=True)
        images += render_board(expected_board, copper_shapes(expected_board), reference_staging, label='Expert reference (not a template)')
        images += render_production(expected_gerbers, reference_staging)
    facts['criterion_caps_from_unavailable_steps'] = steps.caps
    return {'scores': scores, 'facts': facts, 'ready': ready, 'source_ready': source_ready, 'images': images, 'critical': critical}
