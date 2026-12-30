from collections import Counter, defaultdict
import math
import re


def outline_check(segments):
    if not segments:
        return {'pass': False, 'reason': 'No outline conductors'}
    tolerance = 0.01
    nodes = []
    buckets = defaultdict(list)
    edges = []
    adjacency = defaultdict(list)

    def node_for(point):
        cell = tuple(math.floor(value / tolerance) for value in point)
        for offset_x in (-1, 0, 1):
            for offset_y in (-1, 0, 1):
                for index in buckets[(cell[0] + offset_x, cell[1] + offset_y)]:
                    if math.dist(nodes[index], point) <= tolerance:
                        return index
        index = len(nodes)
        nodes.append(point)
        buckets[cell].append(index)
        return index

    for segment in segments:
        points = segment['points_mm']
        if len(points) < 2 or not all(math.isfinite(value) for point in points for value in point):
            return {'pass': False, 'reason': 'Invalid outline coordinates'}
        start, end = node_for(points[0]), node_for(points[-1])
        edge = len(edges)
        edges.append((start, end))
        adjacency[start].append(edge)
        adjacency[end].append(edge)
    components = []
    unseen = set(range(len(edges)))
    while unseen:
        pending = [unseen.pop()]
        component = set(pending)
        while pending:
            for node in edges[pending.pop()]:
                for neighbor in adjacency[node]:
                    if neighbor in unseen:
                        unseen.remove(neighbor)
                        component.add(neighbor)
                        pending.append(neighbor)
        components.append(component)

    def bounds(component):
        points = [point for index in component for point in segments[index]['points_mm']]
        return [(min(point[axis] for point in points), max(point[axis] for point in points)) for axis in (0, 1)]

    outer = max(components, key=lambda component: math.prod(high - low for low, high in bounds(component)))
    straight = [segments[index]['points_mm'] for index in outer if 'radius_mm' not in segments[index]]
    if straight:
        direction = max(straight, key=lambda points: math.dist(points[0], points[-1]))
        angle = math.atan2(direction[-1][1] - direction[0][1], direction[-1][0] - direction[0][0])
        cosine, sine = math.cos(angle), math.sin(angle)
        segments = [{**segment, 'points_mm': [(horizontal * cosine + vertical * sine,
                                               -horizontal * sine + vertical * cosine)
                                              for horizontal, vertical in segment['points_mm']]} for segment in segments]
    extent = bounds(outer)
    sizes = [high - low for low, high in extent]
    dimensions = all(abs(actual - expected) <= 0.01 for actual, expected in zip(sorted(sizes), (55.245, 75.946)))
    closed = all(len(adjacency[node]) == 2 for edge in outer for node in edges[edge])
    radius = 3.048
    deviations = []
    measured_length = 0.0
    arc_radii = []
    covered_corners = set()
    for index in outer:
        segment = segments[index]
        points = segment['points_mm']
        if 'radius_mm' in segment:
            arc_radii.append(segment['radius_mm'])
        measured_length += sum(math.dist(first, second) for first, second in zip(points, points[1:]))
        for first, second in zip(points, points[1:]):
            for fraction in (0.0, 0.25, 0.5, 0.75, 1.0):
                point = [start + fraction * (end - start) for start, end in zip(first, second)]
                offsets = [abs(value - (low + high) / 2) - (high - low) / 2 + radius
                           for value, (low, high) in zip(point, extent)]
                distance = math.hypot(*(max(value, 0) for value in offsets)) + min(max(offsets), 0) - radius
                deviations.append(abs(distance))
                if all(value > radius / 4 for value in offsets):
                    covered_corners.add(tuple(value > (low + high) / 2 for value, (low, high) in zip(point, extent)))
    perimeter = 2 * sum(sizes) - 8 * radius + 2 * math.pi * radius
    contour = (max(deviations, default=math.inf) <= 0.02
               and all(abs(actual - radius) <= 0.02 for actual in arc_radii)
               and len(covered_corners) == 4 and abs(measured_length - perimeter) <= 0.15)
    contained = all(all(low - 0.01 <= value <= high + 0.01 for value, (low, high) in zip(point, extent))
                    for component in components for index in component for point in segments[index]['points_mm'])
    return {'pass': bool(dimensions and closed and contour and contained), 'dimensions_ok': dimensions,
            'closed_outer_contour': closed, 'complete_rounded_contour': contour, 'other_contours_contained': contained,
            'size_mm': sizes, 'max_contour_deviation_mm': max(deviations, default=0), 'corner_count': len(covered_corners),
            'arc_radius_range_mm': [min(arc_radii), max(arc_radii)] if arc_radii else [],
            'perimeter_mm': measured_length, 'expected_perimeter_mm': perimeter, 'contour_count': len(components),
            'basis': 'All outer outline segments; arcs flattened at 0.002mm. Internal cutouts belong to scope.'}


def component_ref(terminal):
    return terminal['pin'].rsplit('.', 1)[0].upper()


def regulator_pin(terminal):
    return (re.fullmatch(r'VCAP[ _-]*[12]?', terminal['name'].strip(), re.I)
            or ('STM32F405RG' in terminal['part'].upper()
                and terminal['pin'].rsplit('.', 1)[-1] in ('31', '47')))


def buzzer_pin(terminal):
    return (re.fullmatch(r'(?:BUZZER|BUZ|BZ)\d+', component_ref(terminal))
            or re.search(r'BUZZER|蜂鸣|MLT-5020|CMT-5023', terminal['part'], re.I))


def switch_output(terminal):
    return (re.fullmatch(r'Q\d+', component_ref(terminal))
            and terminal['name'].strip().upper() in ('C', 'D', 'COLLECTOR', 'DRAIN'))


def trace_role(net, terminals):
    reasons = []
    unresolved_power = []
    io_types = ('IN', 'OUT', 'BI', 'INPUT', 'OUTPUT', 'BIDIRECTIONAL')
    signals = [terminal['pin'] for terminal in terminals
               if terminal['type'].upper() in io_types
               and not terminal['name'].strip().isdigit()
               and terminal['name'].upper() not in ('SW', 'LX', 'OUT', 'OUT1', 'OUT2')]
    for terminal in terminals:
        name = terminal['name'].upper()
        part = terminal['part'].upper()
        supply_name = re.fullmatch(r'(?:[ADP]?VDD\w*|[ADP]?VSS\w*|[ADP]?VCC\w*|GND\w*|EP_GND|AGND|PGND|VBAT|VBUS|VBB|P?VIN|P?VOUT)', name)
        if terminal['type'].upper() in ('POWER', 'POWER_IN', 'POWER_OUT', 'POWER INPUT', 'POWER OUTPUT'):
            supply_name = supply_name or name in ('IN', 'OUT', 'INPUT', 'OUTPUT', 'TAB/OUT', 'TAB/VOUT')
            if not supply_name:
                unresolved_power.append(f"{terminal['pin']} {name}")
        if supply_name and (terminal['type'].upper() not in io_types or name in ('VDD', 'VSS', 'VCC', 'GND', 'VIN', 'VOUT', 'VBAT', 'VBUS', 'VBB')):
            reasons.append(f"{terminal['pin']} {name}")
        if 'A4950' in part and name in ('OUT1', 'OUT2', 'LSS'):
            reasons.append(f"{terminal['pin']} motor-current path {name}")
    # Connected loads and dedicated regulator pins take precedence over library I/O types.
    buzzers = [t['pin'] for t in terminals if buzzer_pin(t)]
    switches = [t['pin'] for t in terminals if switch_output(t)]
    bypasses = [t['pin'] for t in terminals if regulator_pin(t)]
    if buzzers and switches:
        reasons.append(f"Switched buzzer load {buzzers[0]} via {switches[0]}")
    if reasons:
        return 'power', sorted(set(reasons))[:6]
    if bypasses:
        if len(terminals) == 2 and len(bypasses) == 1 and any(
                t['pin'] != bypasses[0] and re.fullmatch(r'C\d+', component_ref(t)) for t in terminals):
            return 'bypass', [f"Dedicated regulator pin {bypasses[0]} to local capacitor only"]
        return 'review', ['Check regulator bypass versus distribution to other loads', *bypasses]
    if buzzers or switches:
        return 'review', ['Check switched-load current versus control or bias', *buzzers, *switches]
    if unresolved_power:
        return 'review', ['Power-typed terminal requires circuit review for distribution, bias or local power bypass; local power bypass has no signal-width upper limit', *unresolved_power[:5]]
    if re.fullmatch(r'(?:GND|AGND|PGND|VSS|VDD|VCC|V\+|VIN|VBUS|\+?12V|\+?5V|\+?3V3|\+?3\.3V)', net, re.I):
        if signals:
            return 'review', ['Supply-like net also reaches input/output pins; resolve supply connectivity from circuit', *signals[:5]]
        return 'power', ['main supply/return net name; no conflicting signal terminal']
    if signals:
        return 'signal', signals[:6]
    return 'review', ['Resolve passive, switched-load or internal-bypass path from circuit; do not infer role from width']


def width_check(widths, nets, pin_functions):
    findings = []
    failures = 0
    counts = Counter()
    for net, summary in sorted(widths.items()):
        terminals = [{'pin': pin, 'part': '', 'name': '', 'type': '', **pin_functions.get(pin, {})}
                     for pin in nets.get(net, [])]
        role, basis = trace_role(net, terminals)
        minimum, maximum = summary['minimum_mm'], summary['maximum_mm']
        finite = math.isfinite(minimum) and math.isfinite(maximum)
        if role == 'power':
            passes = finite and minimum >= 0.305 - 0.01
        elif role == 'signal':
            passes = finite and minimum >= 0.254 - 0.01 and maximum <= 0.254 + 0.01
        else:
            passes = finite and minimum >= 0.254 - 0.01
        counts[role] += summary['count']
        failures += not passes
        finding = {'net': net, 'role': role, 'role_basis': basis, 'width_check': bool(passes), **summary}
        if role in ('review', 'bypass'):
            finding['terminals'] = terminals
        findings.append(finding)
    return {'pass': bool(widths and not failures), 'failed_net_count': failures, 'track_counts_by_role': dict(counts),
            'nets': findings, 'requires_circuit_review': any(item['role'] == 'review' for item in findings),
            'basis': 'Every active native copper LINE/ARC, grouped by net with exact width extrema and example IDs. '
                     'Pour/filled-region strokes and non-copper graphics excluded. Power widening allowed; '
                     'unresolved net roles require independent R5 circuit review.'}
