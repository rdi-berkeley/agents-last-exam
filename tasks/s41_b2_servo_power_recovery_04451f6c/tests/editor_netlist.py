import collections
import json
import math

from evidence import value_si


def reconcile_editor_netlists(schematic_text, board_text):
    schematic = json.loads(schematic_text)['components']
    board = json.loads(board_text)['components']

    def index(components):
        parts = {}
        terminals = {}
        groups = collections.defaultdict(set)
        for component in components.values():
            properties = component['props']
            reference = properties['Designator']
            parts[reference] = properties
            for pin in component.get('pinInfoMap', {}).values():
                terminal = reference + '.' + str(pin['number'])
                net = str(pin.get('net', ''))
                terminals[terminal] = net
                groups[net or ('unconnected:' + terminal)].add(terminal)
        topology = {terminal: groups[net or ('unconnected:' + terminal)] for terminal, net in terminals.items()}
        return parts, terminals, topology

    schematic_parts, schematic_pins, schematic_topology = index(schematic)
    board_parts, board_pins, board_topology = index(board)
    property_changes = collections.defaultdict(list)
    value_changes = []
    for reference in sorted(schematic_parts.keys() & board_parts.keys()):
        source, target = schematic_parts[reference], board_parts[reference]
        for key in source.keys() | target.keys():
            if source.get(key) != target.get(key):
                property_changes[key].append([reference, str(source.get(key))[:180], str(target.get(key))[:180]])
        source_value, target_value = source.get('Value', ''), target.get('Value', '')
        if source_value != target_value:
            source_number, target_number = value_si(source_value), value_si(target_value)
            if source_number is None or target_number is None or not math.isclose(source_number, target_number, rel_tol=1e-8):
                value_changes.append([reference, source_value, target_value])
    topology_changes = []
    aliases = []
    for terminal in sorted(schematic_pins.keys() & board_pins.keys()):
        if schematic_topology[terminal] != board_topology[terminal]:
            topology_changes.append({'terminal': terminal, 'schematic_net': schematic_pins[terminal], 'pcb_net': board_pins[terminal],
                                     'schematic_only_peers': sorted(schematic_topology[terminal] - board_topology[terminal])[:8],
                                     'pcb_only_peers': sorted(board_topology[terminal] - schematic_topology[terminal])[:8]})
        elif schematic_pins[terminal] != board_pins[terminal]:
            aliases.append([terminal, schematic_pins[terminal], board_pins[terminal]])
    missing = schematic_pins.keys() ^ board_pins.keys()
    missing_connected = [terminal for terminal in missing if len(schematic_topology.get(terminal, board_topology.get(terminal, set()))) > 1]
    return {'component_counts': [len(schematic_parts), len(board_parts)],
            'component_reference_differences': sorted(schematic_parts.keys() ^ board_parts.keys())[:32],
            'terminal_counts': [len(schematic_pins), len(board_pins)],
            'missing_terminal_count': len(missing), 'missing_connected_terminal_count': len(missing_connected),
            'missing_terminal_examples': sorted(missing)[:32],
            'topology_discrepancy_count': len(topology_changes), 'topology_examples': topology_changes[:24],
            'assembly_value_discrepancy_count': len(value_changes), 'assembly_value_examples': value_changes[:24],
            'equivalent_net_label_difference_count': len(aliases), 'equivalent_net_label_examples': aliases[:16],
            'exported_property_differences': {key: {'count': len(rows), 'examples': rows[:4]} for key, rows in sorted(property_changes.items())},
            'scope': 'Read-only native-editor exports, compared by designator, assembly value and complete terminal-group membership. Property and label differences are disclosed separately, not silently cleared; no importChanges or native design repair is performed.'}
