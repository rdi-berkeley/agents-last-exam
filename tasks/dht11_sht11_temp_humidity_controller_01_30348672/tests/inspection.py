import collections
import itertools
import json
import math
import re
from pathlib import Path

from shapely.geometry import Point, box
from shapely.ops import unary_union

from contracts import BLOCKS, buzzer_drive, capacitor_conflicts, capacitor_properties, frequency_value, graph_errors, is_capacitor, partition, same_component_value, same_value, pin_owner
from geometry import GEOMETRY_EPSILON, path_geometry, arc_sweep
from native import MIL
from render import frame
from outline import board_outline, mounting_shapes


def specified_component_findings(board, schematic):
    findings = []
    for pin in ('S1.2', 'S1.3'):
        if re.search(r'(?:^|[^A-Za-z])(?:SDA|SCL)(?:$|[^A-Za-z])', schematic['pins'].get(pin, ''), re.IGNORECASE):
            findings.append('SHT15 protocol net misnamed as I2C: '+pin)
    for name in sorted(set(board['components']) | set(schematic['components'])):
        if not is_capacitor(name):
            continue
        properties = {kind: data['components'][name]['properties']
                      for kind, data in [('pcb', board), ('schematic', schematic)] if name in data['components']}
        quantities = {kind: capacitor_properties(props) for kind, props in properties.items()}
        for field in ('capacitance', 'voltage'):
            if any(field in values['problems'] for values in quantities.values()):
                findings.append({'component': name, 'quantity': field, 'problem': f'invalid or conflicting capacitor {field}', 'quantities': quantities})
        if name == 'C4' and any(values['voltage'] is not None and values['voltage'] < 16 for values in quantities.values()):
            findings.append({'component': name, 'quantity': 'voltage', 'problem': 'C4 voltage rating is below 16 V', 'quantities': quantities})
        if len(properties) == 2:
            for field in capacitor_conflicts(properties['pcb'], properties['schematic']):
                if any(field in values['problems'] for values in quantities.values()):
                    continue
                findings.append({'component': name, 'quantity': field, 'problem': f'PCB capacitor {field} differs from schematic', 'quantities': quantities})
    return findings


def component_errors(actual, expected, names):
    errors = []
    for name in sorted(names):
        if name not in actual:
            errors.append({'component': name, 'problem': 'missing'})
            continue
        observed = actual[name]['properties']
        target = expected[name]['properties']
        identity = str(observed.get('Manufacturer Part') or observed.get('Value') or observed.get('LCSC Part Name') or observed.get('Name') or '').upper()
        if name not in {'R3', 'BUZZER1'} and target.get('Value') and not same_component_value(observed.get('Value'), target['Value'], name):
            errors.append({'component': name, 'problem': 'value', 'actual': observed.get('Value'), 'expected': target['Value']})
        if name.startswith('Q') and 'S8050' not in identity:
            errors.append({'component': name, 'problem': 'not specified S8050'})
        if name.startswith('D') and name != 'DC1' and '1N4007RLG' not in identity:
            errors.append({'component': name, 'problem': 'not specified flyback diode'})
    return errors


def owned_capacitor_bom_issues(public_issues, rows, schematic):
    owned = set()
    for issue in public_issues:
        if not isinstance(issue, dict) or 'quantity' not in issue:
            continue
        name, field = issue['component'], issue['quantity']
        row = rows.get(name)
        if row is None or name not in schematic['components']:
            continue
        documented = capacitor_properties({'Value': row['value']})
        selected = capacitor_properties(schematic['components'][name]['properties'])
        if (documented[field] is not None and selected[field] is not None
                and field not in documented['problems']
                and math.isclose(documented[field], selected[field], rel_tol=1e-8, abs_tol=1e-15)):
            owned.add(f'{name}: capacitor {field} differs from native component or has conflicting quantities')
    return owned


def width_findings(board):
    power_net = board['pins'].get('U1.40')
    problems = []
    for index, track in enumerate(board['tracks'] + board['arcs']):
        if track['layerId'] not in {1, 2}:
            continue
        required = 0.635 if track['netName'] == power_net else 0.381
        actual = track['width'] * MIL
        if actual + 0.0001 < required:
            problems.append({'track': index, 'net': track['netName'], 'width_mm': actual, 'required_mm': required})
    return problems


def via_findings(board):
    problems = []
    power_net = board['pins'].get('U1.40')
    for index, via in enumerate(board['vias']):
        drill, diameter = via['holeDiameter'] * MIL, via['viaDiameter'] * MIL
        minimum = 0.305 if via['netName'] == power_net else 0.3
        if drill + 0.0001 < minimum or diameter + 0.0001 < 0.6 or diameter <= drill:
            problems.append({'via': index, 'drill_mm': drill, 'diameter_mm': diameter, 'minimum_drill': minimum})
        for rule in board['rules'].values():
            context = rule.get('ruleContext', {})
            if 'maxRadius' in context and (diameter > context['maxRadius']*MIL*2 + 0.0001 or drill > context['maxInner']*MIL*2 + 0.0001):
                problems.append({'via': index, 'problem': 'exceeds native design-rule maximum'})
    return problems


def footprint_findings(board, reference, library):
    def distances(pads):
        answer = collections.defaultdict(list)
        for first, second in itertools.combinations(pads, 2):
            key = tuple(sorted((first['pin'], second['pin'])))
            answer[key].append(math.dist(first['position_mm'], second['position_mm']))
        return {key: sorted(values) for key, values in answer.items()}
    def compare(actual_pads, expected_pads):
        actual_distances, expected_distances = distances(actual_pads), distances(expected_pads)
        mismatch = []
        if collections.Counter(pad['pin'] for pad in actual_pads) != collections.Counter(pad['pin'] for pad in expected_pads):
            mismatch.append('pad numbering/multiplicity differs')
        for pair, values in expected_distances.items():
            actual = actual_distances.get(pair, [])
            if len(actual) == len(values) and any(abs(first-second) > 0.15 for first, second in zip(actual, values)):
                mismatch.append('pin-pitch geometry differs by over 0.15 mm')
                break
        return mismatch
    findings = []
    for name in sorted(board['components']):
        if name not in reference['components']:
            continue
        package = reference['components'][name]['footprint_name']
        actual_pads = [pad for pad in board['pads'] if pad['refdes'] == name]
        records = library[package]
        comparisons = [compare(actual_pads, record['pads']) for record in records]
        expected_pads = [pad for pad in reference['pads'] if pad['refdes'] == name]
        if expected_pads:
            comparisons.append(compare(actual_pads, expected_pads))
        if not comparisons:
            continue
        mismatch = min(comparisons, key=len)
        if mismatch:
            findings.append({'component': name, 'issues': mismatch,
                             'candidate_package': board['components'][name]['footprint_name'],
                             'specified_package': package,
                             'comparison_basis': 'built-in library or protected reference' if records else 'reference (no library record)'})
    return findings


def outline_facts(board, shapes):
    bounds = frame(board)
    left, bottom, right, top = bounds
    outline = board_outline(board)
    main = outline['outer']
    nominal_outline = box(*bounds).buffer(-2.499).buffer(2.499, resolution=128)
    outline_deviation = main.hausdorff_distance(nominal_outline) if main is not None else None
    holes = mounting_shapes(board)
    copper_union = unary_union([item['shape'] for item in shapes])
    hole_facts = [{'center_mm': list(hole.centroid.coords)[0], 'diameter_mm': math.sqrt(hole.area/math.pi)*2,
                   'circle_deviation_mm': hole.hausdorff_distance(hole.centroid.buffer(1.75, resolution=128)),
                   'copper_distance_mm': hole.distance(copper_union), 'cuts_copper': hole.intersection(copper_union).area > 1e-6}
                  for hole in holes]
    return {'bounds_mm': bounds, 'dimensions_mm': [right-left, top-bottom], 'holes': hole_facts,
            'outline_findings': outline['findings'], 'outline_loop_count': outline['loop_count'],
            'outline_primitive_count': outline['primitive_count'], 'outline_join_tolerance_mm': outline['join_tolerance_mm'],
            'rounded_outline_deviation_mm': outline_deviation}


def layout_facts(board, copper, shapes, include_outline=True):
    positions = {name: [round(value, 4) for value in part['position_mm']] for name, part in board['components'].items()}
    distances = {}
    for first, second in [('C4', 'DC1'), ('C4', 'SW2'), ('C5', 'DC1'), ('C5', 'C4'), ('C6', 'S1'),
                          ('S1', 'RELAY1'), ('S1', 'BUZZER1'), ('X1', 'U1'), ('C2', 'U1'), ('C3', 'U1')]:
        if first in positions and second in positions:
            distances[first + ':' + second] = round(math.dist(positions[first], positions[second]), 4)
    trace_lengths = collections.Counter()
    for track in board['tracks']:
        if track['layerId'] in {1, 2}:
            trace_lengths[track['netName']] += math.dist((track['startX'], track['startY']), (track['endX'], track['endY'])) * MIL
    for track in board['arcs']:
        chord = math.dist((track['startX'], track['startY']), (track['endX'], track['endY'])) * MIL
        angle = abs(math.radians(arc_sweep(track)))
        trace_lengths[track['netName']] += chord * angle / (2 * math.sin(angle/2)) if angle else chord
    labels = [dict(text=item['text'], layer=item['layerId'], xy_mm=[item['x']*MIL, item['y']*MIL]) for item in board['strings']]
    labels += [dict(text=item['value'], layer=item['layerId'], xy_mm=[item['x']*MIL, item['y']*MIL])
               for item in board['attributes'] if item.get('valueVisible') and item.get('value') and item.get('x') is not None]
    visible = {item['text'] for item in labels if item['layer'] in (3, 4)}
    ground = board['pins'].get('U1.20')
    ground_layers = sorted({item['layer'] for item in shapes if item['kind'] == 'pour' and item['net'] == ground}) if shapes is not None else None
    return {**(outline_facts(board, shapes) if include_outline else {}),
            'component_positions_mm': positions, 'distances_mm': distances,
            'ground_pour_layers': ground_layers, 'copper_audit': copper,
            'trace_lengths_mm': dict(trace_lengths), 'labels': labels,
            'missing_refdes': sorted(set(board['components']) - visible),
            'pins': board['pins'], 'part_count': len(board['components']),
            'pin_positions_mm': {f"{pad['refdes']}.{pad['pin']}": pad['position_mm'] for pad in board['pads']
                                 if pad['refdes'] in {'U1', 'X1', 'C2', 'C3', 'S1', 'C6'}}}


def circuit_audit(schematic, board, reference_schematic, expected_pins):
    result = {name: [] for name in [*BLOCKS, 'contact_isolation']}
    for name, refs in BLOCKS.items():
        for issue in graph_errors(schematic['pins'], expected_pins, refs):
            result[pin_owner(issue['pin'])].append(issue)
        result[name] += component_errors(schematic['components'], reference_schematic['components'], refs)
    for name in ('R3',):
        if name in schematic['components'] and not same_value(schematic['components'][name]['properties'].get('Value'), reference_schematic['components'][name]['properties'].get('Value')):
            result['specified_design'].append({'component': name, 'problem': 'specified value differs'})
    if 'BUZZER1' in schematic['components']:
        properties = schematic['components']['BUZZER1']['properties']
        frequency = frequency_value(properties.get('Value'))
        if frequency is None or not math.isclose(frequency, 2600, rel_tol=1e-8):
            result['specified_design'].append({'component': 'BUZZER1', 'problem': 'specified buzzer frequency differs'})
        if any(buzzer_drive(properties.get(field)) == 'active' for field in ('Value', 'Drive Type', 'Buzzer Type')):
            result['specified_design'].append({'component': 'BUZZER1', 'problem': 'active buzzer selected instead of passive'})
    return result


def deduction_score(issues, maximum=5, cap=None):
    count = len({issue.get('component', issue.get('pin', '').split('.')[0]) or json.dumps(issue, sort_keys=True)
                 if isinstance(issue, dict) else str(issue) for issue in issues})
    return max(0, maximum - min(count, cap if cap is not None else maximum)) / maximum
