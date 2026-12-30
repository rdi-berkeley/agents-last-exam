import csv
import hashlib
import json
import math
from pathlib import Path

from scoring import CAPS


STAGES = ('initial', 'aligned', 'current', 'transfer')
ORIGINALS = ('X01', 'X02', 'X03', 'X04')
ROUTE_FIELDS = ('x', 'y', 'yaw', 'trailer_x', 'trailer_y', 'trailer_yaw')
POSE_FIELDS = ('sim_s', 'x_m', 'y_m', 'yaw_rad')


class InvalidOriginal(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise InvalidOriginal(message)


def content(path):
    try:
        return path.read_bytes()
    except (FileNotFoundError, IsADirectoryError, NotADirectoryError) as error:
        raise InvalidOriginal(f'Missing native evidence: {path}') from error


def finite(value):
    return isinstance(value, (float, int)) and not isinstance(value, bool) and math.isfinite(value)


def invalid_constant(value):
    raise InvalidOriginal(f'Nonfinite JSON number: {value}')


def parse_json(payload, location):
    try:
        value = json.loads(payload, parse_constant=invalid_constant)
    except (json.JSONDecodeError, UnicodeError) as error:
        raise InvalidOriginal(f'Malformed native JSON: {location}') from error
    pending = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, dict):
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
        elif isinstance(item, float):
            require(math.isfinite(item), f'Nonfinite native JSON: {location}')
    return value


def document(path, kind=dict):
    value = parse_json(content(path), path)
    require(isinstance(value, kind), f'Wrong JSON root in {path}')
    return value


def mapping(value, location):
    require(isinstance(value, dict), f'Missing native object: {location}')
    return value


def within(root, relative):
    require(isinstance(relative, str) and bool(relative), f'Missing relative native path in {root}')
    path = (root / relative).resolve()
    require(path.is_relative_to(root.resolve()), f'Native path leaves its stage: {relative}')
    return path


def digest(path):
    return hashlib.sha256(content(path)).hexdigest()


def table(path, fields, minimum=1):
    try:
        text = content(path).decode('utf-8-sig')
        reader = csv.DictReader(text.splitlines())
        require(reader.fieldnames is not None and set(fields)<=set(reader.fieldnames),
                f'Missing CSV columns in {path}')
        rows = list(reader)
        for row in rows:
            require(None not in row and all(row[key] is not None for key in fields), f'Incomplete CSV row in {path}')
            for key in fields:
                row[key] = float(row[key])
                require(math.isfinite(row[key]), f'Nonfinite CSV field in {path}')
    except (csv.Error, UnicodeError, ValueError) as error:
        raise InvalidOriginal(f'Invalid native CSV: {path}: {error}') from error
    require(len(rows)>=minimum, f'Empty or truncated native CSV: {path}')
    if 'sim_s' in fields:
        require(all(before['sim_s']<after['sim_s'] for before,after in zip(rows, rows[1:])),
                f'Nonmonotonic native clock: {path}')
    return rows


def audit_stage(folder, name, stage, order, sites):
    directory = folder / name
    proposal = mapping(stage.get('proposal'), f'{name}.proposal')
    spec = document(directory / 'operative_spec.json')
    require(spec.get('map')==sites['map'], f'{name}: inconsistent map specification')
    document(directory / 'startup_packet.json')
    metadata = document(directory / 'global_costmap.json')
    observed = mapping(stage.get('observed_costmap'), f'{name}.observed_costmap')
    grid = content(directory / 'global_costmap.bin')
    require(len(grid)==sites['map']['width_cells']*sites['map']['height_cells'], f'{name}: invalid native map length')
    actual_hash = hashlib.sha256(grid).hexdigest()
    require(actual_hash==observed.get('raw_sha256')==metadata.get('raw_sha256'), f'{name}: inconsistent map digest')
    ledger = document(directory / 'action_ledger.json', list)
    queries = stage.get('queries')
    require(isinstance(queries, list) and bool(queries), f'{name}: missing native queries')
    require(len(queries)<=sum(role['query_limit'] for role in order['vehicles'].values()),
            f'{name}: query budget exceeded')
    require(all(isinstance(row, dict) and isinstance(row.get('query_id'), str) for row in queries+ledger),
            f'{name}: invalid action ledger')
    by_id = {row['query_id']: row for row in queries}
    require(len(by_id)==len(queries) and len(ledger)==len(queries)
            and {row['query_id']: row for row in ledger}==by_id, f'{name}: inconsistent action ledger')
    for query_id, query in by_id.items():
        action_folder = within(directory, query_id)
        action = document(action_folder / 'plan_action.json')
        require(all(key in query and value==query[key] for key,value in action.items()),
                f'{name}/{query_id}: action differs from ledger')
        require(all(key in action for key in ('goal_id', 'status', 'error_code', 'planner_pid', 'raw_pose_count')),
                f'{name}/{query_id}: incomplete action result')
        require(action['planner_pid']==stage.get('planner_pid'), f'{name}/{query_id}: planner identity differs')
        count = action['raw_pose_count']
        require(isinstance(count, int) and count>=0, f'{name}/{query_id}: invalid pose count')
        if count:
            raw = document(action_folder / 'raw_path.json')
            poses = raw.get('poses')
            require(isinstance(poses, list) and len(poses)==count, f'{name}/{query_id}: incomplete raw path')
            for pose in poses:
                native_pose = mapping(mapping(pose, 'raw pose').get('pose'), 'raw pose.pose')
                for field, components in (('position', ('x', 'y', 'z')), ('orientation', ('x', 'y', 'z', 'w'))):
                    vector = mapping(native_pose.get(field), f'raw pose.{field}')
                    require(all(finite(vector.get(component)) for component in components), f'{name}/{query_id}: invalid pose')
    hashes = stage.get('paths_sha256', stage.get('current_paths_sha256', {}))
    routes = proposal.get('routes', proposal.get('current_routes', {}))
    require(isinstance(hashes, dict) and isinstance(routes, dict), f'{name}: invalid route inventory')
    for actor, route in routes.items():
        path = within(directory, mapping(route, 'route').get('path'))
        table(path, ROUTE_FIELDS, minimum=3)
        require(digest(path)==hashes.get(actor), f'{name}/{actor}: inconsistent two-axle route digest')
    if name=='transfer' and stage.get('operating_bay'):
        route = mapping(proposal.get('bay_route'), 'bay_route')
        path = within(directory, route.get('path'))
        table(path, ROUTE_FIELDS, minimum=3)
        require(digest(path)==stage.get('bay_route_sha256'), 'transfer: inconsistent revised route digest')
    return {'queries': len(queries), 'map_sha256': actual_hash, 'routes': len(routes)}


def audit_original(folder, order_path, plant_path, site_path):
    order = json.loads(order_path.read_bytes())
    sites = json.loads(site_path.read_bytes())
    report = {'work_id': order['work_id'], 'valid': False, 'stages': {}}
    try:
        raw = document(folder / 'rig_record.json')
        require(raw.get('work_id')==order['work_id'], 'Original record belongs to another work order')
        for label, path in (('order', order_path), ('fixture', plant_path), ('sites', site_path)):
            expected_hash = hashlib.sha256(path.read_bytes()).hexdigest()
            require(raw.get(f'{label}_sha256')==expected_hash, f'Original {label} digest differs')
        stages = mapping(raw.get('stages'), 'stages')
        for name in STAGES:
            report['stages'][name] = audit_stage(folder, name, mapping(stages.get(name), name), order, sites)
        motion = mapping(raw.get('motion'), 'motion')
        traces = {}
        for actor in order['vehicles']:
            directory = folder / 'execution' / actor
            native = document(directory / 'native_result.json')
            require(native==motion.get(actor), f'{actor}: native result differs from rig record')
            require(finite(native.get('start_sim_s')) and finite(native.get('terminal_sim_s')),
                    f'{actor}: missing native time range')
            tractor = table(directory / 'trajectory.csv', (*POSE_FIELDS, 'v_x_mps', 'v_y_mps', 'omega_radps'), 2)
            trailer = table(directory / 'trailer.csv', (*POSE_FIELDS, 'articulation_rad'), 2)
            for track in (tractor, trailer):
                require(track[0]['sim_s']<=native['start_sim_s']+.012
                        and track[-1]['sim_s']>=native['terminal_sim_s']-.012,
                        f'{actor}: native trace does not cover execution')
            require(len(tractor)==len(trailer) and all(abs(front['sim_s']-rear['sim_s'])<=.006
                                                     for front,rear in zip(tractor,trailer)),
                    f'{actor}: axle traces are not synchronized')
            contacts_path = directory / 'contact_events.csv'
            contacts = table(contacts_path, ('sim_s',), minimum=0)
            with contacts_path.open(encoding='utf-8-sig', newline='') as stream:
                require({'collision1', 'collision2'}<=set(csv.DictReader(stream).fieldnames or []),
                        f'{actor}: invalid contact log')
            require(len(contacts)==native.get('obstacle_contact_count'), f'{actor}: contact count differs')
            traces[actor] = {'samples': len(tractor), 'terminal_sim_s': native['terminal_sim_s']}
        for name in ('gate_pose.csv', 'transfer_pose.csv', 'bay_lock_pose.csv'):
            poses = table(folder / 'execution' / name, (*POSE_FIELDS, 'z_m'), 2)
            require(poses[-1]['sim_s']>=max(item['terminal_sim_s'] for item in traces.values())-.012,
                    f'{name}: equipment trace ends early')
        journal = folder / 'execution/control_journal.jsonl'
        previous = None
        count = 0
        try:
            stream = journal.open(encoding='utf-8-sig')
        except (FileNotFoundError, IsADirectoryError, NotADirectoryError) as error:
            raise InvalidOriginal(f'Missing control journal: {journal}') from error
        with stream:
            try:
                for line in stream:
                    if not line.strip():
                        continue
                    row = mapping(parse_json(line, journal), 'control row')
                    stamp = row.get('sim_s')
                    require(finite(stamp) and (previous is None or stamp>previous), 'Invalid control journal clock')
                    wire = mapping(row.get('wire'), 'control wire')
                    mapping(wire.get('input'), 'control input')
                    mapping(wire.get('response'), 'control response')
                    state = mapping(row.get('state'), 'native state')
                    commands = mapping(row.get('command'), 'applied commands')
                    for actor in order['vehicles']:
                        mapping(state.get(actor), f'{actor} native state')
                        command = commands.get(actor)
                        require(isinstance(command, list) and len(command)==3
                                and all(finite(value) for value in command[:2]) and isinstance(command[2], bool),
                                f'{actor}: invalid applied command')
                    previous = stamp
                    count += 1
            except UnicodeError as error:
                raise InvalidOriginal('Invalid UTF-8 control journal') from error
        require(count>=2 and previous>=max(item['terminal_sim_s'] for item in traces.values())-.052,
                'Missing or truncated control journal')
        report.update(valid=True, traces=traces, journal_rows=count)
    except InvalidOriginal as error:
        report['candidate_error'] = str(error)
    return report


def score_original(scorer, job, submission):
    from runner.fixtures import runner_fixture

    group, order_path, plant_path, site_path = job
    case = order_path.stem
    folder = submission / 'runs' / case
    audit = audit_original(folder, order_path, plant_path, site_path)
    if not audit['valid']:
        return {'work_id': case, 'points': dict.fromkeys(CAPS, 0.), 'score': 0., 'original_artifact_audit': audit}
    order = json.loads(order_path.read_bytes())
    sites = json.loads(site_path.read_bytes())
    fixture, survey, _ = runner_fixture(plant_path)
    expected = {**json.loads((scorer.EXPERT / 'live_expectations.json').read_bytes())[case], 'survey': survey}
    result = scorer.score_one(order, folder, sites, fixture, expected)
    scorer.review_result(result, order, sites, fixture, folder)
    result.update(group=group, original_artifact_audit=audit)
    return result
