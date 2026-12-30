from contextvars import ContextVar
import csv
import hashlib
import math
from pathlib import Path


FIELDS = ('L', 'Lrev', 'Ncusp', 'E_tractor', 'E_trailer', 'E_rig', 'J_tractor', 'J_rig')
COLUMNS = ('x', 'y', 'yaw', 'trailer_x', 'trailer_y', 'trailer_yaw')
TOLERANCE_M = .10
ACTIVE_AUDIT = ContextVar('route_metric_audit', default=None)


class InvalidRoute(ValueError):
    pass


def finite(value):
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def path_rows(path):
    with path.open(encoding='utf-8-sig', newline='') as stream:
        try:
            reader = csv.DictReader(stream)
            if reader.fieldnames is None or not set(COLUMNS) <= set(reader.fieldnames):
                raise InvalidRoute('Missing two-axle CSV columns')
            count = 0
            for row in reader:
                try:
                    poses = tuple(float(row[field]) for field in COLUMNS)
                except (TypeError, ValueError) as error:
                    raise InvalidRoute('Invalid two-axle CSV number') from error
                if not all(math.isfinite(value) for value in poses):
                    raise InvalidRoute('Nonfinite two-axle CSV number')
                count += 1
                yield poses[:3], poses[3:]
            if count < 3:
                raise InvalidRoute('Route needs at least three two-axle poses')
        except (csv.Error, UnicodeError) as error:
            raise InvalidRoute('Unreadable two-axle CSV') from error


def recompute(rows, robot, rig, risk_regions):
    from check_plan import polygon_hits_rectangle, transformed_footprint
    from coupled_path import pose_between

    footprints = (robot['footprint_m'], rig['trailer_footprint_m'])
    radii = [max(math.hypot(*point) for point in body) for body in footprints]
    risks = sorted(((region['value'] / region['scale_max'],
                     tuple(region['rect'][key] for key in ('xmin', 'ymin', 'xmax', 'ymax')))
                    for region in risk_regions), reverse=True)
    length = reverse = tractor_exposure = trailer_exposure = rig_exposure = 0.
    cusps = 0
    previous_direction = None
    previous = None
    for current in rows:
        if previous is None:
            previous = current
            continue
        tractor_start, trailer_start = previous
        tractor_stop, trailer_stop = current
        previous = current
        distance = math.dist(tractor_start[:2], tractor_stop[:2])
        tractor_delta = tractor_stop[2] - tractor_start[2]
        trailer_delta = trailer_stop[2] - trailer_start[2]
        if not all(math.isfinite(value) for value in (distance, tractor_delta, trailer_delta)):
            raise InvalidRoute('Route displacement overflow')
        tractor_angle = math.remainder(tractor_delta, math.tau)
        trailer_angle = math.remainder(trailer_delta, math.tau)
        length += distance
        if distance > 1e-9:
            heading = tractor_start[2] + tractor_angle / 2
            longitudinal = ((tractor_stop[0] - tractor_start[0]) * math.cos(heading)
                            + (tractor_stop[1] - tractor_start[1]) * math.sin(heading))
            direction = 1 if longitudinal > 0 else -1 if longitudinal < 0 else 0
            if direction < 0:
                reverse += distance
            if direction:
                cusps += previous_direction is not None and direction != previous_direction
                previous_direction = direction
        if distance <= 1e-8 or not risks:
            continue
        corner_travel = max(distance + abs(tractor_angle) * radii[0],
                            math.dist(trailer_start[:2], trailer_stop[:2]) + abs(trailer_angle) * radii[1])
        if not math.isfinite(corner_travel):
            raise InvalidRoute('Route corner displacement overflow')
        steps = max(1, math.ceil(corner_travel / .0125))
        for index in range(steps):
            fraction = (index + .5) / steps
            bodies = (transformed_footprint(pose_between(tractor_start, tractor_stop, fraction), footprints[0]),
                      transformed_footprint(pose_between(trailer_start, trailer_stop, fraction), footprints[1]))
            tractor_risk, trailer_risk = (
                next((weight for weight, rectangle in risks if polygon_hits_rectangle(body, rectangle, 0)), 0.)
                for body in bodies)
            tractor_exposure += distance * tractor_risk / steps
            trailer_exposure += distance * trailer_risk / steps
            rig_exposure += distance * max(tractor_risk, trailer_risk) / steps
    base = length + .5 * reverse + 2 * cusps
    values = dict(zip(FIELDS, (length, reverse, cusps, tractor_exposure, trailer_exposure,
                              rig_exposure, base + 3 * tractor_exposure, base + 3 * rig_exposure)))
    if not all(finite(value) for value in values.values()):
        raise InvalidRoute('Route metric overflow')
    return values


def compare(claim, expected):
    claim = claim if isinstance(claim, dict) else {}
    failures = {}
    maximum_error = 0.
    for field in FIELDS:
        offered = claim.get(field)
        if not finite(offered):
            failures[field] = 'missing or not a finite JSON number'
        elif field == 'Ncusp':
            if offered != expected[field]:
                failures[field] = 'does not match geometric direction changes'
        else:
            error = abs(offered - expected[field])
            if math.isfinite(error):
                maximum_error = max(maximum_error, error)
            if error > TOLERANCE_M:
                failures[field] = 'outside absolute metric tolerance'
    return {'valid': not failures, 'recomputed': expected, 'failed_fields': failures,
            'maximum_error_m': maximum_error}


def initial_metrics(root, raw, request, fixture, sites, actor):
    stage = raw.get('stages', {}).get('initial', {})
    if not isinstance(stage, dict):
        return {'valid': False, 'reason': 'Missing initial stage'}
    proposal = stage.get('proposal')
    routes = proposal.get('routes') if isinstance(proposal, dict) else None
    route = routes.get(actor) if isinstance(routes, dict) else None
    if not isinstance(route, dict) or not isinstance(route.get('path'), str):
        return {'valid': False, 'reason': 'Missing initial route declaration'}
    directory = (Path(root) / 'initial').resolve()
    path = (directory / route['path']).resolve()
    if not path.is_relative_to(directory):
        return {'valid': False, 'reason': 'Initial route leaves its stage'}
    try:
        with path.open('rb') as stream:
            digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        if digest != stage.get('paths_sha256', {}).get(actor):
            return {'valid': False, 'reason': 'Initial route digest mismatch'}
        expected = recompute(path_rows(path), sites['robot'], fixture['vehicles'][actor]['rig'],
                             request['risk_regions'])
    except (FileNotFoundError, IsADirectoryError, NotADirectoryError, InvalidRoute) as error:
        return {'valid': False, 'reason': str(error)[:240]}
    return compare(route.get('metrics'), expected)


def install(scorer):
    if getattr(scorer, '_route_metric_adapter', False):
        return
    import dispatch_check
    import robust_check

    original_sections = robust_check.full_planned_sections
    original_amended = dispatch_check.amended_path
    original_score = scorer.score_one

    def checked_sections(root, raw, request, fixture, sites, actor, at):
        sections_valid = original_sections(root, raw, request, fixture, sites, actor, at)
        report = initial_metrics(root, raw, request, fixture, sites, actor)
        audit = ACTIVE_AUDIT.get()
        if audit is not None:
            audit.setdefault('initial', {})[actor] = report
        return sections_valid and report['valid']

    def checked_amended(request, stage, actor, root, rig):
        accepted = original_amended(request, stage, actor, root, rig)
        if not accepted:
            return False
        metrics = stage['proposal']['current_routes'][actor]['metrics']
        failures = [field for field in FIELDS if not finite(metrics.get(field))]
        if 'Ncusp' not in failures and metrics['Ncusp'] != 1:
            failures.append('Ncusp')
        audit = ACTIVE_AUDIT.get()
        if audit is not None:
            audit.setdefault('current', {})[actor] = {
                'valid': not failures, 'failed_fields': failures, 'verified_cusps': 1,
                'other_metrics': 'independently accepted by amended_path'}
        return not failures

    def checked_score(request, *args, **kwargs):
        audit = {}
        token = ACTIVE_AUDIT.set(audit)
        try:
            result = original_score(request, *args, **kwargs)
            result['evidence']['route_metric_checks'] = audit
            return result
        finally:
            ACTIVE_AUDIT.reset(token)

    robust_check.full_planned_sections = checked_sections
    dispatch_check.amended_path = checked_amended
    robust_check.score_one = checked_score
    scorer.score_one = checked_score
    scorer._route_metric_adapter = True


def attach_metric_checks(details, originals, episodes):
    records = []
    for origin, results in (('original', originals), ('replay', episodes)):
        for result in results:
            checks = result.get('evidence', {}).get('route_metric_checks', {})
            if checks:
                records.append({'origin': origin, 'case': result['work_id'], 'checks': checks})
    criteria = tuple(details)
    locations = {item['origin'] + ':' + item['case']: criteria[index % len(criteria)]
                 for index, item in enumerate(records)}
    details['replanning']['route_metric_diagnostic_locations'] = locations
    details['replanning']['route_metric_tolerance_m'] = TOLERANCE_M
    details['replanning']['route_cusp_comparison'] = 'exact geometric count; initial count is unrestricted'
    for criterion in criteria:
        details[criterion]['route_metric_checks'] = [
            item for item in records if locations[item['origin'] + ':' + item['case']] == criterion]
