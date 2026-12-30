import hashlib
import json
import math
from pathlib import Path

from common import CandidateFailure
from planning_contract import finite_number


def finite_tree(value):
    if isinstance(value, float) and not math.isfinite(value):
        raise CandidateFailure('nonfinite numeric value')
    if isinstance(value, dict):
        for child in value.values():
            finite_tree(child)
    elif isinstance(value, list):
        for child in value:
            finite_tree(child)


def candidate_json(root, relative, schema, schema_ok):
    path = (root / relative).resolve()
    if not path.is_relative_to(root):
        raise CandidateFailure(f'path outside output: {relative}')
    try:
        value = json.loads(path.read_text())
    except (FileNotFoundError, NotADirectoryError, IsADirectoryError, ValueError) as error:
        raise CandidateFailure(f'{relative}: {error}') from error
    finite_tree(value)
    valid, reason = schema_ok(value, schema)
    if not valid:
        raise CandidateFailure(f'{relative}: {reason}')
    return value


def near(actual, expected):
    if actual is None or expected is None:
        return actual is expected
    return (finite_number(actual) and finite_number(expected)
            and math.isclose(actual, expected, rel_tol=1e-6, abs_tol=1e-9))


def validation_claim_supported(reported_valid, reference_valid):
    return not reported_valid or bool(reference_valid)


def path_values(points, dimension):
    if not isinstance(points, list) or len(points) < 2 or any(
            not isinstance(point, list) or len(point) != dimension or any(
                not finite_number(value) for value in point) for point in points):
        raise CandidateFailure('path must contain at least two finite, correctly dimensioned waypoints')
    length = sum(candidate_distance(start, goal) for start, goal in zip(points, points[1:]))
    if not finite_number(length):
        raise CandidateFailure('path length is not representable as a finite number')
    return length


def candidate_distance(start, goal):
    if len(start) != len(goal) or any(not finite_number(value) for value in (*start, *goal)):
        raise CandidateFailure('distance requires finite, equally dimensioned coordinates')
    distance = math.dist(start, goal)
    if not finite_number(distance):
        raise CandidateFailure('coordinate distance is not representable as a finite number')
    return distance


def benchmark_problem(config, model, scene, dimension):
    baseline = config['problems'][model]
    overrides = baseline.get('per_scenario') or {}
    if not isinstance(overrides, dict):
        raise CandidateFailure(f'{model}: per_scenario must be an object')
    problem = overrides.get(scene, baseline)
    if not isinstance(problem, dict) or any(
            not isinstance(problem.get(key), list) or len(problem[key]) != dimension or any(
                not finite_number(value) for value in problem[key])
            for key in ('start', 'goal')):
        raise CandidateFailure(f'{model}/{scene}: start/goal must be finite vectors with {dimension} joints')
    candidate_distance(problem['start'], problem['goal'])
    return problem


def benchmark_scenarios(config, robots, rows):
    observed = {}
    for row in rows:
        if row['model_id'] in robots:
            observed.setdefault(row['scene_id'], set()).add(row['model_id'])
    assignments = {robot: {} for robot in robots}
    identities = set()
    for scene in config['scenarios']:
        identity = scene['scene_id']
        if identity in identities:
            raise CandidateFailure('duplicate configured scene identities')
        identities.add(identity)
        if 'model_id' in scene:
            selected = [scene['model_id']]
        elif 'model_ids' in scene:
            selected = scene['model_ids']
        else:
            selected = sorted(observed.get(identity, robots))
        if not isinstance(selected, list) or not selected or any(
                not isinstance(robot, str) or robot not in robots for robot in selected):
            raise CandidateFailure(f'{identity}: invalid robot association')
        for robot in selected:
            assignments[robot][identity] = scene
    return assignments


def benchmark_categories(assignments):
    required = {'open', 'direct_edge_blocked', 'constrained'}
    notes = []
    for robot, scenes in assignments.items():
        missing = required - {scene['requirement'] for scene in scenes.values()}
        if missing:
            notes.append(f'{robot}: missing scenario categories {sorted(missing)}')
    return notes


def audit_runs(out, config, summary, robots, schema_ok, min_seeds):
    root = Path(out).resolve()
    rows = summary['rows']
    notes, run_notes, paths = [], [], []
    expected_paths = 0
    scene_specs = {item['scene_id']: item for item in config['scenarios']}
    try:
        assignments = benchmark_scenarios(config, robots, rows)
    except CandidateFailure as error:
        return {'runs_ok': False, 'run_notes': [str(error)], 'consistent': False,
                'notes': [str(error)], 'paths': [], 'required_paths': 0, 'rows': len(rows)}
    run_notes.extend(benchmark_categories(assignments))
    seeds = config['rrt']['seeds']
    grouped_rows = {}
    for row in rows:
        grouped_rows.setdefault((row['model_id'], row['scene_id']), []).append(row)
    for robot, scenes in assignments.items():
        for scene in scenes:
            matching = grouped_rows.get((robot, scene), [])
            if not any(row['planner'] == 'astar' for row in matching):
                run_notes.append(f'{robot}/{scene}: no A* result')
            actual = [row['seed'] for row in matching if row['planner'] == 'rrt']
            if set(actual) != set(seeds) or len(actual) != len(seeds) or len(set(actual)) < min_seeds:
                run_notes.append(f'{robot}/{scene}: RRT seed coverage/uniqueness differs from configuration')
    try:
        finite_tree(config)
        finite_tree(summary)
        frozen = root / 'stage3/config/benchmark.json'
        if summary['benchmark_config_sha256'] != hashlib.sha256(frozen.read_bytes()).hexdigest():
            raise CandidateFailure('summary configuration hash differs from frozen configuration')
        if candidate_json(root, summary['benchmark_config'], 'benchmark_config', schema_ok) != config:
            raise CandidateFailure('summary references different benchmark settings')
    except CandidateFailure as error:
        notes.append(str(error))
    identities, result_files = set(), set()
    scene_hashes = {}
    for row in rows:
        label = f"{row['model_id']}/{row['scene_id']}/{row['run_id']}"
        successful = row['status'] == 'success'
        expected_paths += sum(successful or row[key] is not None for key in ('path_raw', 'path_final'))
        loaded = {}
        try:
            identity = (row['model_id'], row['scene_id'], row['run_id'])
            if identity in identities:
                raise CandidateFailure('duplicate run identity')
            identities.add(identity)
            if row['scene_id'] not in assignments.get(row['model_id'], {}):
                raise CandidateFailure('run names an undeclared robot/scene association')
            result_path = (root / row['result']).resolve()
            if result_path in result_files:
                raise CandidateFailure('multiple runs reference the same result file')
            result_files.add(result_path)
            result = candidate_json(root, row['result'], 'plan_result', schema_ok)
            for key in ('planner', 'status'):
                if result[key] != row[key]:
                    raise CandidateFailure(f'result/summary {key} mismatch')
            for key in ('model_id', 'scene_id', 'run_id', 'reason'):
                if key in result and key in row and result[key] != row[key]:
                    raise CandidateFailure(f'result/summary {key} mismatch')
            if row['planner'] == 'rrt' and 'seed' in result and result['seed'] != row['seed']:
                raise CandidateFailure('result/summary seed mismatch')
            budget_keys = ('max_time_s', 'max_state_queries', 'max_expansions_or_iterations', 'max_nodes')
            reported_budget = result.get('budget')
            if isinstance(reported_budget, dict) and any(
                    key in reported_budget and reported_budget[key] != config['budget'][key] for key in budget_keys):
                raise CandidateFailure('result budget differs from frozen settings')
            statistics = {'planning_time_s': result['planning_time_s'],
                          'expansions_or_iterations': result['stats']['expansions_or_iterations'],
                          'nodes': result['stats']['nodes'], 'state_queries': result['collision']['state_queries']}
            if 'edge_queries' in row and 'edge_queries' in result['collision']:
                statistics['edge_queries'] = result['collision']['edge_queries']
            if any(value < 0 or not near(row[key], value) for key, value in statistics.items()):
                raise CandidateFailure('result/summary measured statistics mismatch or negative measurement')
            from planning_contract import validate_budget
            validate_budget(result, config['budget'])
        except CandidateFailure as error:
            notes.append(f'{label}: {error}')
            run_notes.append(f'{label}: result unavailable or inconsistent')
            result = None
        if row['scene_id'] not in assignments.get(row['model_id'], {}):
            continue
        robot = robots[row['model_id']]
        try:
            problem = benchmark_problem(config, row['model_id'], row['scene_id'], len(robot['arm_joints']))
        except CandidateFailure as error:
            notes.append(f'{label}: {error}')
            run_notes.append(f'{label}: invalid benchmark problem')
            continue
        for variant in ('raw', 'final'):
            try:
                relative = row[f'path_{variant}']
                if relative is None:
                    if successful:
                        raise CandidateFailure('successful run is missing its path')
                    if row[f'path_length_{variant}_rad'] is not None:
                        raise CandidateFailure('path length reported without a path')
                    continue
                document = candidate_json(root, relative, 'joint_path', schema_ok)
                for key in ('model_id', 'scene_id', 'planner'):
                    if document[key] != row[key]:
                        raise CandidateFailure(f'path/summary {key} mismatch')
                if document['variant'] != variant or (row['planner'] == 'rrt' and document['seed'] != row['seed']):
                    raise CandidateFailure('path variant/seed mismatch')
                scene = row['scene_id']
                if scene not in scene_hashes:
                    scene_path = (root / scene_specs[scene]['scene_file']).resolve()
                    if not scene_path.is_relative_to(root):
                        raise CandidateFailure('scene file outside output')
                    try:
                        scene_hashes[scene] = hashlib.sha256(scene_path.read_bytes()).hexdigest()
                    except (FileNotFoundError, NotADirectoryError, IsADirectoryError) as error:
                        raise CandidateFailure(f'scene file unavailable: {error}') from error
                if document['scene_sha256'] != scene_hashes[scene]:
                    raise CandidateFailure('path scene hash mismatch')
                resolution = document['validation_eps_m']
                if resolution <= 0 or ('validation_eps_m' in config and not near(resolution, config['validation_eps_m'])) or (
                        'planning_eps_m' in config and resolution >= config['planning_eps_m']):
                    raise CandidateFailure('path validation resolution differs from frozen/finer settings')
                points = document['waypoints']
                length = path_values(points, len(robot['arm_joints']))
                if document['joint_names'] != robot['arm_joints'] or any(
                        len(problem[key]) != len(robot['arm_joints']) or candidate_distance(points[index], problem[key]) > 1e-9
                        for key, index in (('start', 0), ('goal', -1))):
                    raise CandidateFailure('path endpoints/joint ordering mismatch')
                if not near(document['path_length_rad'], length) or not near(row[f'path_length_{variant}_rad'], length):
                    raise CandidateFailure('recomputed path length differs from path/summary')
                if variant == 'final' and row['final_valid'] is not document['valid']:
                    raise CandidateFailure('summary final_valid differs from saved path')
                loaded[variant] = document
                paths.append({'row': row, 'document': document, 'label': f'{label}/{variant}'})
            except CandidateFailure as error:
                notes.append(f'{label}/{variant}: {error}')
                run_notes.append(f'{label}/{variant}: path unavailable or inconsistent')
        if result is not None:
            try:
                if successful:
                    length = path_values(result['path'], len(robot['arm_joints']))
                    if not near(result['path_cost'], length) or not any(
                            len(result['path']) == len(document['waypoints']) and all(
                                candidate_distance(left, right) <= 1e-9 for left, right in zip(result['path'], document['waypoints']))
                            for document in loaded.values()):
                        raise CandidateFailure('result path/cost does not match either saved raw or final path')
                    for key, index in (('start_error_rad', 0), ('goal_error_rad', -1)):
                        actual = candidate_distance(result['path'][index], problem['start' if index == 0 else 'goal'])
                        if not near(row[key], actual) or (key in result and not near(result[key], actual)):
                            raise CandidateFailure(f'recomputed {key} mismatch')
                elif result['path'] not in (None, []) or result['path_cost'] is not None:
                    raise CandidateFailure('unsuccessful result claims a successful path/cost')
                elif any(row[key] is not None for key in ('start_error_rad', 'goal_error_rad')) or row['final_valid'] is True:
                    raise CandidateFailure('unsuccessful run without a path reports path measurements')
            except CandidateFailure as error:
                notes.append(f'{label}: {error}')
    return {'runs_ok': bool(rows) and not run_notes, 'run_notes': run_notes[:8],
            'consistent': bool(rows) and not notes, 'notes': notes[:8],
            'paths': paths, 'required_paths': expected_paths, 'rows': len(rows)}
