import collections
import json
import re

from table_audit import bounded_row
from evidence import resistance_ohms


def sense_report_evidence(collected, native, audit):
    devices = audit['shunts'] + audit['alternative_devices']
    subjects = {device['shunt'] for device in devices}
    controllers = {controller for device in devices for controller in device['controllers']}
    subjects.update(controllers)
    analog_nets = {net for terminal, net in native['pcb_pins'].items()
                   if terminal.rsplit('.', 1)[0] in controllers and re.search(
                       r'agnd|avss|vref|reference', native['schematic_pins'].get(terminal, {}).get('pin_name', ''), re.I)}
    analog_parts = {terminal.rsplit('.', 1)[0] for terminal, net in native['pcb_pins'].items() if net in analog_nets}
    subjects.update(sorted(analog_parts, key=lambda reference: (resistance_ohms(native['parts'][reference]['attributes']) != 0, reference))[:16])
    pairs = set()
    for device in devices:
        for leg in device['legs']:
            subjects.update(component['reference'] for component in leg['series_components'])
            pairs.update(tuple(sorted((segment['from'], segment['to']))) for segment in leg['segment_checks'])
    terminals = {terminal for terminal in native['pcb_pins'] if terminal.rsplit('.', 1)[0] in subjects}
    terminal_pattern = re.compile(r'(?<![\w.])(?:' + '|'.join(re.escape(terminal) for terminal in sorted(terminals, key=len, reverse=True)) + r')(?![\w.])') if terminals else None
    parts = []
    for reference in sorted(subjects):
        part = native['parts'][reference]
        pins = {terminal: {'net': net, 'pin_name': native['schematic_pins'].get(terminal, {}).get('pin_name', '')}
                for terminal, net in native['pcb_pins'].items() if terminal.rsplit('.', 1)[0] == reference}
        parts.append({'reference': reference, 'attributes': {key: part['attributes'].get(key, '') for key in
                      ('Value', 'Description', 'Manufacturer Part', 'Resistance')}, 'terminals': pins})
    indexed = {entry['path']: entry for entry in collected['inventory']}
    candidates = []
    for filename, rows in collected['raw_tables']:
        source = next((entry for path, entry in indexed.items() if filename == path or filename.startswith(path + ':')), {})
        for number, row in enumerate(rows, 2):
            text = json.dumps(row, ensure_ascii=False)
            found = set(terminal_pattern.findall(text)) if terminal_pattern else set()
            matches = [pair for pair in pairs if set(pair) <= found]
            descriptive = bool(re.search(r'path|route|tap|pickup|kelvin|sense|analog|return', text, re.I))
            related = any(terminal.rsplit('.', 1)[0] in {device['shunt'] for device in devices} for terminal in found)
            if not matches and not (found and descriptive):
                continue
            candidates.append({'location': f'{filename}:row{number}', 'row': bounded_row(row),
                               'matched_native_segment_endpoints': matches, 'native_terminals': sorted(found),
                               'report_index': source.get('index_locations', [])[:2],
                               'comparison_declared': source.get('comparison_declared', False),
                               'priority': (not bool(matches), not related, not descriptive, not source.get('indexed', False), text)})
    candidates.sort(key=lambda entry: entry['priority'])
    selected = []
    selected_locations = set()
    used = 0

    def add(entry):
        nonlocal used
        output = {key: value for key, value in entry.items() if key != 'priority'}
        size = len(json.dumps(output, ensure_ascii=False))
        if entry['location'] not in selected_locations and len(selected) < 64 and used + size <= 36000:
            selected.append(output)
            selected_locations.add(entry['location'])
            used += size

    for pair in sorted(pairs):
        for entry in [entry for entry in candidates if pair in entry['matched_native_segment_endpoints']][:2]:
            add(entry)
    for entry in candidates:
        add(entry)
    return {'method': 'Topology-reserved native context and actual submitted table rows for every selected phase, independent of generic keyword budgets. Original endpoints, widths, lengths and purpose fields are retained with source row locations and report-index context. Submitted rows are claims, not proof: compare them with independently inspected native conductor segments. Native endpoint membership alone does not establish physical continuity or Kelvin pickup quality.',
            'fitted_parts_and_controller_returns': parts, 'analog_reference_nets': sorted(analog_nets),
            'omitted_analog_neighbor_parts': max(0, len(analog_parts) - 16),
            'native_segment_pairs': sorted(pairs), 'reported_rows': selected,
            'selection': {'matching_rows': len(candidates), 'selected_rows': len(selected), 'omitted_rows': len(candidates) - len(selected),
                          'text_budget': 36000, 'selected_characters': used, 'maximum_rows': 64,
                          'row_limits': '32 fields/240 characters per field; no row-order requirement. Selection omissions are not candidate failures.'}}
