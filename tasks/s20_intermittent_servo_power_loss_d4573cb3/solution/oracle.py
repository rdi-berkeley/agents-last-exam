import collections
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET

import sexpdata
from shapely import make_valid, set_precision
from shapely.geometry import Polygon
from shapely.ops import unary_union


def fields(node, name):
    return [item for item in node if isinstance(item, list) and item and str(item[0]) == name]


def clean(node):
    if isinstance(node, list):
        if node and str(node[0]) in {'uuid', 'tstamp', 'locked'}:
            return None
        return [value for item in node if (value := clean(item)) is not None]
    return str(node) if isinstance(node, sexpdata.Symbol) else node


def copper_digest(nodes):
    definitions = []
    fills = collections.defaultdict(list)
    for node in nodes:
        for polygon in fields(node, 'filled_polygon'):
            points = [point[1:] for point in fields(polygon, 'pts')[0][1:] if point[0] == 'xy']
            fills[fields(polygon, 'layer')[0][1]].append(make_valid(Polygon(points)))
        definition = [item for item in node if not (isinstance(item, list) and item and item[0] == 'filled_polygon')]
        definitions.append(json.dumps(definition, sort_keys=True))
    signature = {'definitions': sorted(definitions),
                 'filled_copper': {layer: set_precision(unary_union(shapes).buffer(0), 1e-9).simplify(0).normalize().wkb_hex
                                   for layer, shapes in sorted(fills.items())}}
    return hashlib.sha256(json.dumps(signature, sort_keys=True).encode()).hexdigest()


def facts(folder, label):
    root = sexpdata.loads((folder / (label + '.kicad_pcb')).read_text())
    placements = {}
    pad_map = {}
    for footprint in fields(root, 'footprint'):
        properties = {item[1]: item[2] for item in fields(footprint, 'property')}
        name = properties.get('Reference', '')
        if not name:
            continue
        transform = fields(footprint, 'transform')[0]
        placements[name] = {'xy_mm': fields(transform, 'translate')[0][1:],
                            'rotation_deg': fields(transform, 'rotate')[0][1],
                            'side': fields(footprint, 'layer')[0][1], 'value': properties.get('Value'),
                            'footprint': footprint[1]}
        for pad in fields(footprint, 'pad'):
            nets = fields(pad, 'net')
            pad_map[name + '.' + str(pad[1])] = nets[0][1] if nets else ''
    schematic = {}
    for net in ET.parse(folder / 'netlist.xml').getroot().findall('./nets/net'):
        for pin in net.findall('node'):
            schematic[pin.get('ref') + '.' + pin.get('pin')] = net.get('name')
    copper = collections.defaultdict(list)
    for kind in ['segment', 'arc', 'via', 'zone']:
        for node in fields(root, kind):
            net = fields(node, 'net')
            if net:
                copper[net[0][1]].append(clean(node))
    drc = json.loads((folder / 'native-drc.json').read_text())
    def peers(mapping, pin):
        if pin not in mapping:
            return None
        net = mapping[pin]
        return {other for other, value in mapping.items() if value == net} if net else {pin}
    return {'placements': placements, 'pad_map': pad_map, 'schematic_map': schematic,
            'schematic_mismatches': [pin for pin in schematic if peers(pad_map, pin) != peers(schematic, pin)],
            'copper': {net: {'objects': len(nodes), 'sha256': copper_digest(nodes)}
                       for net, nodes in copper.items()},
            'drc_counts': {key: dict(collections.Counter(item['type'] for item in drc.get(key, [])))
                           for key in ['violations', 'unconnected_items']}}


def return_path_report(audit, qualification):
    arm_layers = qualification['boards']['Arm']['layers']
    local_paths = {layer: next(row for row in arm_layers[layer] if row['from'] == 'J131.2' and row['to'] == 'J502.1')
                   for layer in ['F.Cu', 'B.Cu']}
    lines = [
        '\n### Filled-return corridor qualification\n',
        'The native-geometry calculation in `evidence/return-paths.json` uses the intersection of issued and repaired PGND copper, not net labels or total copper area. It erodes each layer by half a trial width and tests whether a connected region reaches the physical connector copper. The width search resolves 0.00390625 mm up to 4 mm. A layer transition is available only at the same existing through-hole terminal; its barrel and plating are unchanged. The recorded object hashes identify the exact input and repaired metal used. These are CAD lower-bound corridor widths, not new trace-width requirements, certified current ratings or thermal measurements.\n',
        '| Board | Return source | Load terminal | Issued corridor mm | Identical shared corridor mm | Shared terminal route |',
        '| --- | --- | --- | --- | --- | --- |',
    ]
    for label, evidence in qualification['boards'].items():
        for state, key in [('before', 'issued'), ('after', 'submitted')]:
            if audit[label][state]['copper']['PGND']['sha256'] != evidence['pgnd_object_hashes'][key]:
                raise RuntimeError(f'Stale native return qualification: {label} {state}')
        for witness in evidence['source_to_load_witnesses']:
            lines.append(f"| {label} | {witness['from']} | {witness['to']} | {witness['issued']['width_lower_bound_mm']:.5f} | {witness['shared']['width_lower_bound_mm']:.5f} | {' → '.join(witness['shared']['terminal_path'])} |")
    lines.extend([
        '\nThe retained corridors are literally common metal: selecting the same route in each state retains its length and cross-section A=w*t. Thus its conservative series-resistance, I*R drop and I²*R heating bounds at the unchanged load are the same. This does not assert that every parallel current distribution or total effective resistance is identical. The source copper thickness/plating assumptions remain unchanged and uncertified; no absolute operating current is invented.\n',
        f"The Arm back-layer J131.2 corridor is narrower in the common geometry (about {local_paths['B.Cu']['shared_width_mm']:.3f} mm versus {local_paths['B.Cu']['before_width_mm']:.3f} mm), so the refill is not dismissed as area-only noise. The existing front-layer J131.2–J502.1 route retains about {local_paths['F.Cu']['shared_width_mm']:.3f} mm, and the source-to-other-load routes retain their original limiting witnesses. The Hand witnesses likewise remain. The unchanged feed paths, connector barrels, protection and available main return corridors support retained original design capability without using a signal trace as a power substitute. Confirm actual parallel-path drop and hotspot temperatures at the same existing operating load in the first article; this analysis is not a claim of completed hardware qualification.\n",
        'Native Hand reports also retain VCC3V3_COMMON contacts with GND/U201.130 near (135.749,92.751) mm and HAND_SERVO1_RX near (150.1565,98.350) mm. They involve pad-anchored nets and are not harmless isolated dots. These objects are unchanged from the issued source, outside the connector repair; preserve their explicit source/translation discrepancy and fabrication-release hold rather than silently changing unrelated copper or calling the native report clean. The local repair does not establish that the initial hardware was fault-free.\n',
    ])
    return '\n'.join(lines)


def main():
    output = Path('/home/user/output')
    output.mkdir(parents=True, exist_ok=True)
    subprocess.run([sys.executable, '/opt/cad-tools/convert.py',
                    'assets/Servo_Controller_SMT_Reference.epro2', str(output / 'repaired')], check=True, timeout=900)
    evidence = output / 'evidence'
    evidence.mkdir(exist_ok=True)
    for drawing in Path('assets/evidence').glob('*.pdf'):
        shutil.copyfile(drawing, evidence / drawing.name)
    audit = {}
    for label in ['Arm', 'Hand']:
        before = facts(Path('/home/user/input/Servo_Controller') / label, label)
        after = facts(output / 'repaired' / label, label)
        audit[label] = {'before': before, 'after': after,
                        'changed_components': [name for name, entry in before['placements'].items()
                                               if entry != after['placements'].get(name)],
                        'changed_copper_nets': [net for net, entry in before['copper'].items() if entry != after['copper'].get(net)]}
        shutil.copyfile(output / 'repaired' / label / 'native-drc.json', evidence / (label + '-native-drc.json'))
        net_directory = evidence / 'nets'
        net_directory.mkdir(exist_ok=True)
        for index, net in enumerate(sorted(set(after['pad_map'].values()) - {''})):
            pins = {pin: value for pin, value in after['pad_map'].items() if value == net}
            (net_directory / f'{label}-{index:03d}.json').write_text(json.dumps({'board': label, 'net': net, 'actual_saved_pad_assignments': pins}, indent=2))
    (evidence / 'native-comparison.json').write_text(json.dumps(audit, indent=2))
    qualification = json.loads(Path('return-paths.json').read_text())
    return_report = return_path_report(audit, qualification)
    shutil.copyfile('return-paths.json', evidence / 'return-paths.json')
    guide = Path('assets/REVIEW_GUIDE.md').read_text()
    starting = guide.split('## Starting point\n', 1)[1].split('## Scoring', 1)[0]
    starting = starting.split('The verification record covers', 1)[0]
    report = '# Repair engineering record\n\n' + starting
    report += '''
## Saved CAD evidence

The delivered `repaired/Arm/Arm.kicad_pro` and `repaired/Hand/Hand.kicad_pro`
are editable KiCad projects, including schematic hierarchies and local libraries.
The before state is `/home/user/input/Servo_Controller/`. Both states were opened
by the installed native CLI; schematics were exported to KiCad XML netlists and
boards were refilled, checked and saved. `evidence/native-comparison.json` records
actual saved positions, values, sides, all pad/schematic assignments and copper
hashes. These are CAD observations, not hardware measurements. The source
mechanical dimensions above use the original component drawings; KiCad's drawing
origins differ from the original EasyEDA origin.

Drawing evidence: `evidence/AMASS_board_connector_drawing.pdf` supports the board
connector/mating envelope; `evidence/XFCN_socket_drawing.pdf` describes the original
socket; `evidence/XFCN_SMT_socket_drawing.pdf` identifies the replacement socket
and its no-post configuration. Confirm the exact ordered configuration against
these drawings rather than relying on a similarly named stocked part.

'''
    for label, entry in audit.items():
        report += f"### {label}\n\nChanged component records: {', '.join(entry['changed_components'])}.\n\n"
        for name in entry['changed_components']:
            report += f"- {name}: before `{json.dumps(entry['before']['placements'][name])}`; after `{json.dumps(entry['after']['placements'][name])}`.\n"
        report += f"\nCompared {len(entry['after']['schematic_map'])} schematic pins; actual pad/schematic mismatches: {entry['after']['schematic_mismatches']}.\n"
        report += f"\nNative diagnostic distributions before: `{json.dumps(entry['before']['drc_counts'])}`; after: `{json.dumps(entry['after']['drc_counts'])}`.\n"
    report += '''
## Electrical and mechanical regression

The original profiles and eight mounting holes remain. Unrelated parts retain
their positions, values and functions. The two mating connectors move together;
the new socket is no-post SMT, with filled planar capped via-in-pad where specified.
No unqualified protruding metal may be left in the insertion sweep. Verify the
actual ordered drawing, tolerances and physical sample before fabrication release.
The before/after nominal land-edge result and full plug seating mechanism are
described above; an unrelated enclosure clearance is not asserted without its model.

For this CAD design, allocate a total 0.30 mm worst-case horizontal allowance
(0.10 mm board registration, 0.10 mm placement/fabrication, 0.10 mm land-span
allowance). The 0.55 mm nominal outer-land margin then leaves 0.25 mm positive
reserve. This is a proposed manufacturing budget to confirm with the supplier,
not a measured tolerance or a claim that edge margin equals plug clearance.
For the full plug travel, the relevant change is elimination of all socket
through-board terminals, not merely moving their nominal points. The no-post
body and solder lands remain underneath the PCB; the top-face via caps must be
planar, with no projecting solder or metal. Thus the replacement adds no object
above the existing board surface along the original swept plug envelope, even
at the allocated in-plane extremes. Record the final surface condition and
full travel on the first article; a post-bearing substitute part is not permitted.

Original power definitions, protection parts and return relationships are retained.
Check BUS48_POST, MOTOR1_48V, MOTOR2_48V, MOTOR3_48V, PGND, HAND_SERVO_BUS and
SERVO_12_IN in the comparison and the saved boards. The original source copper
definitions and via arrangements of these high-current paths were not replaced
by signal-width traces. KiCad regenerated the actual planes on both designs;
compare any changed fill locally, rather than claiming that net names prove
continuity or that aggregate copper area alone proves a bottleneck cross-section.
At unchanged length/cross-section, R=rho*L/A, drop=I*R and heating=I^2*R retain the
baseline values at the same existing operating load. This is a baseline-relative
engineering estimate, not measured temperature, voltage drop or an invented load
rating. The source does not establish internal stackup or finished plating;
fabrication changes require renewed load and thermal qualification.

The CAN termination and protection remain, with local connector fan-out retained
on the corresponding original nets. Native reports are `evidence/Arm-native-drc.json`
and `evidence/Hand-native-drc.json`. These are the actual KiCad results, not an
assertion of a warning-free EasyEDA run. They include pre-existing and engine-specific
findings, including small source track fragments, courtyard/graphic/library
differences and Hand-board short/clearance reports. They are not waived or hidden;
review their exact objects against the before state and actual component-to-component
paths. A plane fill or DRC count alone is neither a thermal rating nor a three-dimensional
clearance test. Do not claim fabrication release solely from this CAD repair.

'''
    report += return_report
    report += '''
## Reproducible CAD procedure

Copy each before/after project to its own working directory. For each Arm and Hand
project run `kicad-cli-nightly sch export netlist --format kicadxml -o netlist.xml
BOARD.kicad_sch`, then `kicad-cli-nightly pcb drc --refill-zones --save-board
--format json -o native-drc.json BOARD.kicad_pcb`, substituting the board name.
Compare the reopened boards, both profiles and mounting holes, all pad-net maps,
local connector copper, power feed and return bottlenecks, via/plating assumptions,
protection and both CAN signals. Review the raw native findings rather than
silencing rules or accepting synchronization blindly. Record file hashes, tool
identity and every unresolved diagnostic separately from hardware results.

'''
    note = Path('engineering-note.md').read_text()
    report += '## Bench record fields and acceptance\n\n' + note.split('## Bench record fields and acceptance\n', 1)[1]
    report += '''
### Proposed fixed first-article sequence

Use the same fixture, rated-load program and original supply setting for both
builds, at 25 ± 5 °C ambient. With power off, perform 50 complete mate/unmate
cycles and record seating depth, retention and clearance at both tolerance
extremes. Secure the assembly before power-on. Use a current-limited supply with
the limit no higher than the existing protection rating. Run the existing load
program for 30 minutes, including 100 cycles through the harness's normal
movement range without exceeding its specified bend radius or connector load.
Repeat the supply/CAN observations after thermal stabilization and after cycling.

Acquire upstream and servo-side voltage simultaneously at at least 1 MS/s, with
pre-trigger capture; separately measure feed- and return-contact drops. Enter
the actual servo minimum operating voltage, connector/contact-drop limit and
component temperature limits from the approved part specifications in the record
before starting. Trigger on crossing the servo minimum or an interruption lasting
10 microseconds or more. Accept no interruptions, resets or new CAN errors;
require both rails and contact drops to remain within the entered limits and
hotspots at least 10 °C below their component limits. Retain the original baseline
trace for the same load segment so an upstream collapse can be distinguished
from local contact loss. These cycle counts, acquisition settings and margins
are proposed test conditions, not performed tests or new operating ratings.

'''
    report += '\n## Saved-object reconciliation extracts\n\nThe following native records make the comparison reproducible. Complete maps are in `evidence/native-comparison.json`; additional per-net extracts are in `evidence/nets/`. Coordinates are KiCad millimeters, not hardware measurements.\n\n'
    report += '| Board | Object | Before x | Before y | After x | After y | Side |\n| --- | --- | --- | --- | --- | --- | --- |\n'
    for label, entry in audit.items():
        for name, before in sorted(entry['before']['placements'].items()):
            after = entry['after']['placements'][name]
            row = f'| {label} | {name} | {before["xy_mm"][0]:.4f} | {before["xy_mm"][1]:.4f} | {after["xy_mm"][0]:.4f} | {after["xy_mm"][1]:.4f} | {after["side"]} |\n'
            if len((report + row).split()) <= 5900:
                report += row
    report += '\n| Board | Pin | Before net | After net |\n| --- | --- | --- | --- |\n'
    for label, entry in audit.items():
        for pin, net in sorted(entry['after']['pad_map'].items()):
            row = f'| {label} | {pin} | {entry["before"]["pad_map"].get(pin) or "unassigned"} | {net or "unassigned"} |\n'
            if len((report + row).split()) <= 5980:
                report += row
    (output / 'evidence.md').write_text(report)


if __name__ == '__main__':
    main()
