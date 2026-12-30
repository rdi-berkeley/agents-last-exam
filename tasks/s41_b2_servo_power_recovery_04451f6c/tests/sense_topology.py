import collections
import re

from evidence import resistance_ohms


def sense_label(name):
    return bool(re.search(r'sense|isns|^cs\d|csp|csn|vout|^in[+-]', name, re.I))


def controller_paths(native, by_part, pad, excluded):
    bridges = collections.defaultdict(list)
    endpoints = collections.defaultdict(list)
    for reference, pads in sorted(by_part.items()):
        part = native['parts'].get(reference)
        if part is None:
            # Free board pads (``board-pad:<board>:<id>``, e.g. mounting holes) belong to no
            # fitted component, so they can be neither a series element nor a controller endpoint.
            continue
        value = resistance_ohms(part['attributes'])
        if reference != excluded and value is not None and len(pads) == 2 and pads[0]['net'] != pads[1]['net']:
            for entering, leaving in (pads, pads[::-1]):
                bridges[entering['net']].append((reference, value, entering, leaving))
        if len(pads) >= 5:
            for endpoint in pads:
                endpoints[endpoint['net']].append(endpoint['terminal'])
    pending = collections.deque([(pad['net'], pad['terminal'], [], [], frozenset([pad['net']]))])
    paths = []
    visited_states = 0
    omitted = 0
    while pending and visited_states < 128:
        net, terminal, segments, series, visited = pending.popleft()
        visited_states += 1
        for endpoint in sorted(endpoints[net]):
            paths.append({'controller_terminal': endpoint,
                          'pin_name': native['schematic_pins'].get(endpoint, {}).get('pin_name', ''),
                          'segments': segments + [{'net': net, 'from': terminal, 'to': endpoint}],
                          'series_components': series})
        if len(series) == 4:
            omitted += sum(leaving['net'] not in visited for reference, value, entering, leaving in bridges[net])
            continue
        for reference, value, entering, leaving in bridges[net]:
            if leaving['net'] not in visited:
                pending.append((leaving['net'], leaving['terminal'],
                                segments + [{'net': net, 'from': terminal, 'to': entering['terminal']}],
                                series + [{'reference': reference, 'resistance_ohm': value,
                                           'from': entering['terminal'], 'to': leaving['terminal']}],
                                visited | {leaving['net']}))
    paths.sort(key=lambda path: (not sense_label(path['pin_name']), len(path['series_components']),
                                 path['controller_terminal'], str(path['series_components'])))
    return paths[:32], {'visited_states': visited_states, 'pending_states': len(pending),
                       'depth_limited_edges': omitted, 'omitted_endpoint_paths': max(0, len(paths) - 32)}


def paired_paths(first, second):
    pairs = [(left, right) for left in first for right in second
             if left['controller_terminal'].rsplit('.', 1)[0] == right['controller_terminal'].rsplit('.', 1)[0]
             and left['controller_terminal'] != right['controller_terminal']]

    def rank(pair):
        names = [path['pin_name'] for path in pair]
        channels = [re.search(r'(\d+)$', name) for name in names]
        mismatch = bool(all(channels) and channels[0][1] != channels[1][1])
        return (mismatch, -sum(sense_label(name) for name in names),
                sum(len(path['series_components']) for path in pair),
                tuple(path['controller_terminal'] for path in pair))

    return sorted(pairs, key=rank)


def sense_devices(native, power_nets):
    by_part = collections.defaultdict(list)
    for pad in native['pads']:
        by_part[pad['terminal'].rsplit('.', 1)[0]].append(pad)
    candidates = []
    for reference, part in sorted(native['parts'].items()):
        attributes = part['attributes']
        value = resistance_ohms(attributes)
        pads = sorted(by_part[reference], key=lambda pad: pad['terminal'])
        descriptor = ' '.join(str(attributes.get(key, '')) for key in ('Type', 'Component Type', 'Name', 'Description', 'Value', 'Resistance'))
        if value is None and (not re.search(r'resistor|shunt|ohm|Ω', descriptor, re.I) or re.search(r'capacitor|inductor', descriptor, re.I)):
            continue
        if (value is not None and not 0 < value <= .02) or len(pads) != 2 or not all(pad['net'] for pad in pads) or pads[0]['net'] == pads[1]['net']:
            continue
        discoveries = [controller_paths(native, by_part, pad, reference) for pad in pads]
        pairs = paired_paths(discoveries[0][0], discoveries[1][0])
        primary = list(pairs[0]) if pairs else [paths[0] if paths else None for paths, limits in discoveries]
        controllers = sorted({path['controller_terminal'].rsplit('.', 1)[0] for path in primary if path})
        candidates.append({'shunt': reference, 'resistance_ohm': value, 'pads': pads, 'controllers': controllers,
                           'connections': primary, 'connection_limits': [limits for paths, limits in discoveries],
                           'endpoint_alternatives': [[{'terminal': path['controller_terminal'], 'pin_name': path['pin_name'],
                                                      'series_components': path['series_components']}
                                                     for path in paths[:8]] for paths, limits in discoveries],
                           'recognition': 'typed low resistance' if value is not None else 'typed resistive alternative; resistance not established',
                           'native_attributes': {key: str(attributes[key])[:512] for key in ('Type', 'Component Type', 'Value', 'Resistance', 'Name', 'Description', 'Manufacturer Part') if key in attributes}})
    return sorted(candidates, key=lambda candidate: (not any(pad['net'] in power_nets for pad in candidate['pads']),
                                                      not bool(candidate['controllers']), candidate['shunt']))
