from contextvars import ContextVar
import math

from route_metrics import finite


BOUND_TOLERANCE_S = .050
ANGLE_PARTITIONS = 256
ACTIVE = ContextVar('hold_capacity_context', default=None)


def periodic_points(phase, period, lower, upper):
    first = math.ceil((lower - phase) / period)
    last = math.floor((upper - phase) / period)
    return [phase + index * period for index in range(first, last + 1)]


def support_minimum(polygon, lower, upper):
    candidates = [lower, upper]
    for index, (along, across) in enumerate(polygon):
        candidates.extend(periodic_points(math.atan2(-across, along), math.pi, lower, upper))
        for other_along, other_across in polygon[:index]:
            if (along, across) != (other_along, other_across):
                candidates.extend(periodic_points(math.atan2(along - other_along, across - other_across),
                                                  math.pi, lower, upper))
    return min(max(along * math.cos(angle) - across * math.sin(angle)
                   for along, across in polygon) for angle in candidates) - 1e-12


def heading_interval(rule, permit):
    axis = rule['axis']
    forward = math.atan2(-axis[1], -axis[0])
    center = math.remainder(rule['nominal_heading_rad'] - forward, math.tau)
    width = rule['max_heading_deviation_rad']
    lower, upper = center - width, center + width
    band = permit.get('operative_heading_center_and_half_width_rad') if permit else None
    if band is not None:
        band_center = center + math.remainder(band[0] - rule['nominal_heading_rad'], math.tau)
        lower, upper = max(lower, band_center - band[1]), min(upper, band_center + band[1])
    if not all(finite(value) for value in (lower, upper)) or lower > upper:
        raise RuntimeError('Signed passage heading constraints have no valid intersection')
    return lower, upper


def occupancy_bound(rule, vehicle, robot, rig, permit, leg):
    lower, upper = heading_interval(rule, permit)
    tractor = robot['footprint_m']
    trailer = rig['trailer_footprint_m']
    hitch = rig['tractor_hitch_m']
    drawbar = rig['hitch_to_axle_m']
    articulation = vehicle['drive_interlock']['running_max_articulation_rad']
    back_tractor = [(-along, -across) for along, across in tractor]
    front_trailer = [(along - drawbar, across) for along, across in trailer]
    back_trailer = [(drawbar - along, -across) for along, across in trailer]
    front_minimum = back_minimum = math.inf
    for index in range(ANGLE_PARTITIONS):
        start = lower + (upper - lower) * index / ANGLE_PARTITIONS
        stop = lower + (upper - lower) * (index + 1) / ANGLE_PARTITIONS
        cart_start, cart_stop = start - articulation, stop + articulation
        front = max(support_minimum(tractor, start, stop),
                    support_minimum([(-hitch, 0.)], start, stop)
                    + support_minimum(front_trailer, cart_start, cart_stop))
        back = max(support_minimum(back_tractor, start, stop),
                   support_minimum([(hitch, 0.)], start, stop)
                   + support_minimum(back_trailer, cart_start, cart_stop))
        front_minimum = min(front_minimum, front)
        back_minimum = min(back_minimum, back)
    width = (rule['far_side_m'] - rule['near_side_m']) / math.hypot(*rule['axis'])
    distance = width + front_minimum + back_minimum
    speed = vehicle['drive_interlock']['reverse_speed_mps' if leg == '1' else 'forward_speed_mps']
    if not finite(distance) or distance <= 0 or not finite(speed) or speed <= 0:
        raise RuntimeError('Invalid evaluator-owned passage geometry or speed')
    return {'supported_s': distance / speed, 'occupancy_distance_m': distance,
            'front_support_m': front_minimum, 'rear_support_m': back_minimum,
            'heading_interval_rad': [lower, upper], 'speed_cap_mps': speed}


def certified_bounds(request, robot, rigs, permits=None):
    permits = permits or {}
    return {actor + leg: occupancy_bound(request['resource_rules'][actor], vehicle, robot,
                                         rigs[actor], permits.get(actor + leg), leg)
            for actor, vehicle in request['vehicles'].items() for leg in ('1', '2')}


def supported_claims(claims, passes, supported):
    if not isinstance(claims, dict):
        return None
    bounds = {}
    for passage in passes:
        value = claims.get(passage)
        if (not finite(value) or value <= 0 or passage not in supported
                or value > supported[passage] + BOUND_TOLERANCE_S):
            return None
        bounds[passage] = min(value, supported[passage])
    return bounds


def capacity_cut(claim, claims, windows, supported, *, late=False, at=None):
    from advanced_metrics import same_windows
    from interval_capacity import merged_windows

    if not isinstance(claim, dict):
        return False, {'valid': False, 'reason': 'missing capacity cut'}
    passes = claim.get('passes')
    if (not isinstance(passes, list) or not all(isinstance(passage, str) for passage in passes)
            or (len(passes) != 2 if late else not 2 <= len(passes) <= len(windows))
            or len(set(passes)) != len(passes) or any(passage not in windows for passage in passes)):
        return False, {'valid': False, 'reason': 'invalid passage selection'}
    bounds = supported_claims(claims, passes, supported)
    if bounds is None:
        return False, {'valid': False, 'reason': 'unsupported or invalid duration lower bound'}
    available = {passage: [[max(start, at), stop] for start, stop in windows[passage] if stop > at]
                 if late else windows[passage] for passage in passes}
    if not all(any(stop - start >= bounds[passage] for start, stop in available[passage]) for passage in passes):
        return False, {'valid': False, 'reason': 'passage does not individually fit a window'}
    union = merged_windows([span for intervals in available.values() for span in intervals])
    capacity = sum(stop - start for start, stop in union)
    demand = sum(bounds.values())
    expected = {'capacity_s': capacity, 'demand_s': demand, 'deficit_s': demand - capacity}
    if late:
        expected['evaluated_sim_s'] = at
    window_field = 'window_union_sim_s' if late else 'windows_union_sim_s'
    reported = claim.get(window_field)
    finite_windows = (isinstance(reported, list) and all(isinstance(span, list) and len(span) == 2
                       and all(finite(endpoint) for endpoint in span) for span in reported))
    valid = bool(demand - capacity >= .15 and finite_windows and same_windows(reported, union, .025)
                 and all(finite(claim.get(field)) and abs(claim[field] - value) <= BOUND_TOLERANCE_S
                         for field, value in expected.items())
                 and (late or (len(union) >= 2 and union[-1][1] - union[0][0] >= demand + .15)))
    return valid, {'valid': valid, 'passes': passes, 'available_sim_s': union,
                   'certified_durations_s': bounds, **expected}


def late_capacity(request, rigs, claim, at, physical, robot, permits=None, geometry=None):
    geometry = geometry if geometry is not None else certified_bounds(request, robot, rigs, permits)
    supported = {passage: value['supported_s'] for passage, value in geometry.items()}
    valid, report = capacity_cut(claim, claim.get('minimums_s') if isinstance(claim, dict) else None,
                                 physical.get('normalized_current_windows_sim_s', {}), supported, late=True, at=at)
    report['valid'] = bool(valid and physical.get('joint_stable') and physical.get('held_entirely_outside'))
    return report['valid'], report


def install(scorer):
    if getattr(scorer, '_hold_capacity_adapter', False):
        return
    import advanced_metrics
    import dispatch_check
    import dock_audit
    import robust_check

    original_score = scorer.score_one
    original_minimums = dispatch_check.minimums
    original_passages = dispatch_check.active_passages
    original_late = dock_audit.late_hold

    def capture_passages(packet, request):
        records = original_passages(packet, request)
        context = ACTIVE.get()
        if context is not None and packet['apply_at_sim_s'] >= context['at']:
            context['permits'] = records
            context.pop('geometry', None)
        return records

    def geometry_for(request, rigs, context):
        if 'geometry' not in context:
            context['geometry'] = certified_bounds(request, context['robot'], rigs, context.get('permits'))
            context['audit']['geometry'] = context['geometry']
        return context['geometry']

    def checked_minimums(request, rigs):
        context = ACTIVE.get()
        if context is None:
            return original_minimums(request, rigs)
        geometry = geometry_for(request, rigs, context)
        return {passage: value['supported_s'] for passage, value in geometry.items()}

    def checked_union(proposal, windows, supported):
        valid, report = capacity_cut(proposal.get('infeasibility_cut'), proposal.get('duration_bounds_s'),
                                     windows, supported)
        context = ACTIVE.get()
        if context is not None:
            context['audit']['original_cut'] = report
        return valid

    def checked_late(request, rigs, claim, at, physical):
        context = ACTIVE.get()
        if context is None:
            return original_late(request, rigs, claim, at, physical)
        valid, report = late_capacity(request, rigs, claim, at, physical, context['robot'],
                                      context.get('permits'), geometry_for(request, rigs, context))
        context['audit']['late_cut'] = report
        return valid, report

    def checked_score(request, root, sites, fixture, expected):
        context = None
        if expected['stop_after_release']:
            raw = robust_check.read(root / 'rig_record.json', {})
            current = raw.get('stages', {}).get('current', {})
            context = {'robot': sites['robot'], 'at': current.get('activation_sim_s', math.inf),
                       'audit': {}}
        token = ACTIVE.set(context)
        try:
            result = original_score(request, root, sites, fixture, expected)
            if context is not None:
                result['evidence']['hold_capacity_checks'] = context['audit']
            return result
        finally:
            ACTIVE.reset(token)

    dispatch_check.active_passages = capture_passages
    dispatch_check.minimums = checked_minimums
    robust_check.minimums = checked_minimums
    advanced_metrics.union_proof = checked_union
    robust_check.union_proof = checked_union
    dock_audit.late_hold = checked_late
    robust_check.score_one = checked_score
    scorer.score_one = checked_score
    scorer._hold_capacity_adapter = True


def attach_capacity_checks(details, originals, episodes):
    records = []
    for origin, results in (('original', originals), ('replay', episodes)):
        for result in results:
            checks = result.get('evidence', {}).get('hold_capacity_checks', {})
            if checks:
                records.append({'origin': origin, 'case': result['work_id'], 'checks': checks})
    details['schedule']['hold_capacity_checks'] = records
    details['schedule']['duration_bound_tolerance_s'] = BOUND_TOLERANCE_S
