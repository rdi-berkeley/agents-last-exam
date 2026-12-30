import copy
import json
import math
import os

from common import CandidateFailure, EvaluationError, candidate_json, required_json
from planning_contract import validate_command_exit
from result_contract import validate_plan_result


def _free_state(group):
    for state, label in zip(group['states'], group['labels']):
        if label:
            return list(state)
    raise EvaluationError('Static-base probes require a reference free state')


def _scene(reference):
    scene = copy.deepcopy(required_json(os.path.join(reference['dir'], reference['stage3']['scenes'][0]['file'])))
    scene['obstacles'] = []
    for robot, position in (('ur5e', [.4, -.2, .6]), ('fr3', [4.4, -.2, .6])):
        scene['robots'][robot]['base_transform'] = {
            'position': position, 'quat_wxyz': [math.cos(.21), 0, 0, math.sin(.21)]}
    return scene


def _fixed_bounds(checker, state):
    import mujoco
    import numpy as np

    checker._pose(state)
    vertices = []
    for geom in checker.geoms:
        if geom['body'] not in checker.fixed_base:
            continue
        index = geom['g']
        if index is None or checker.m.geom_type[index] != mujoco.mjtGeom.mjGEOM_MESH:
            raise EvaluationError('Expected official fixed-base reference collision meshes')
        mesh = checker.m.geom_dataid[index]
        start = checker.m.mesh_vertadr[mesh]
        local = checker.m.mesh_vert[start:start + checker.m.mesh_vertnum[mesh]]
        transform = checker._geom_world(geom, checker.d)
        vertices.extend(local @ transform[:3, :3].T + transform[:3, 3])
    if not vertices:
        raise EvaluationError('No fixed-base reference geometry')
    return np.min(vertices, axis=0), np.max(vertices, axis=0)


def _case(name, scene, state, valid, category, edge_category, checker):
    collisions = checker.collisions(state)
    if bool(collisions) == valid:
        raise EvaluationError(f'Static-base diagnostic {name} contradicts independent geometry: {collisions[:3]}')
    scene = copy.deepcopy(scene)
    scene['scene_id'] = 'static_base_' + name
    return {'name': name, 'scene': scene, 'state': list(state), 'valid': valid,
            'category': category, 'edge_category': edge_category, 'reference_collisions': collisions}


def obstacle_cases(reference, robot, cell=False):
    import numpy as np
    from cellref import CellRefChecker
    from refcheck import RefChecker

    scene = _scene(reference)
    stage3 = reference['stage3']
    states = {name: _free_state(stage3['check_states'][name][0]) for name in ('ur5e', 'fr3')}
    state = states['ur5e'] + states['fr3'] if cell else states[robot]
    single = RefChecker(reference['ref_models'], stage3['robots'][robot]['ref_spec'], scene)
    low, high = _fixed_bounds(single, states[robot])
    center = (low + high) / 2
    center[2] = low[2] + .005
    fixed_names = {geom['name'] for geom in single.geoms if geom['body'] in single.fixed_base}

    def checker(selected):
        margin = selected['collision']['obstacle_margin']
        if cell:
            stage4 = reference['stage4']
            return CellRefChecker(reference['ref_models'], stage4['spec_ur'], stage4['spec_fr'], selected, margin)
        return RefChecker(reference['ref_models'], stage3['robots'][robot]['ref_spec'], selected, margin)

    cases = []
    for shape in ('box', 'cylinder'):
        obstacle = {'id': 'base_probe', 'type': shape,
                    'pose': {'position': center.tolist(), 'quat_wxyz': [1, 0, 0, 0]}}
        if shape == 'box':
            obstacle['size'] = [float(high[0] - low[0] + .02), float(high[1] - low[1] + .02), .02]
        else:
            obstacle.update(radius=float(np.linalg.norm(high[:2] - low[:2]) / 2 + .01), length=.02)
        scene['obstacles'] = [obstacle]
        selected = checker(scene)
        collisions = selected.collisions(state)
        if not collisions or any(kind != 'obstacle' or first not in fixed_names or second != 'base_probe'
                                 for kind, first, second in collisions):
            raise EvaluationError(f'{robot} {shape} diagnostic does not isolate fixed-base/obstacle collision: {collisions[:3]}')
        cases.append(_case(f'{robot}_base_{shape}', scene, state, False,
                           'obstacle' if cell else 'link_obstacle', 'obstacle' if cell else 'edge_blocked', selected))
        if shape == 'box':
            obstacle['id'] = 'floor'
            cases.append(_case(f'{robot}_floor_base', scene, state, True, 'free', 'edge_free', checker(scene)))
            raised_floor = copy.deepcopy(scene)
            raised_floor['obstacles'][0]['size'] = [2, 2, 1]
            raised_floor['obstacles'][0]['pose']['position'][2] = float(low[2] + .3)
            cases.append(_case(f'{robot}_floor_moving_link', raised_floor, state, False,
                               'obstacle' if cell else 'link_obstacle', 'obstacle' if cell else 'edge_blocked', checker(raised_floor)))
            obstacle['id'] = 'base_probe'
            obstacle['pose']['position'] = [20, 20, 20]
            cases.append(_case(f'{robot}_separated_obstacle', scene, state, True, 'free', 'edge_free', checker(scene)))
    return cases


def cell_cases(reference):
    from cellref import CellRefChecker

    cases = obstacle_cases(reference, 'ur5e', True) + obstacle_cases(reference, 'fr3', True)
    scene = _scene(reference)
    stage4 = reference['stage4']
    state = cases[0]['state']
    scene['robots']['ur5e']['base_transform'] = {'position': [0, 0, 0], 'quat_wxyz': [1, 0, 0, 0]}
    for angle in (0, math.pi / 2, math.pi, -math.pi / 2):
        for offset_x in (.15, .2, .25, .3, -.15, -.2):
            for offset_y in (0, .1, -.1, .2, -.2):
                scene['robots']['fr3']['base_transform'] = {
                    'position': [offset_x, offset_y, 0],
                    'quat_wxyz': [math.cos(angle / 2), 0, 0, math.sin(angle / 2)]}
                checker = CellRefChecker(reference['ref_models'], stage4['spec_ur'], stage4['spec_fr'], scene)
                collisions = checker.collisions(state)
                ur_names = {'ur:' + geom['name'] for geom in checker.ur.geoms if geom['body'] in checker.ur.fixed_base}
                fr_names = {'fr3:' + geom['name'] for geom in checker.fr.geoms if geom['body'] in checker.fr.fixed_base}
                if collisions and all(kind == 'inter_arm' and first in ur_names and second in fr_names
                                      for kind, first, second in collisions):
                    cases.append(_case('base_base_overlap', scene, state, False, 'inter_arm', 'edge_inter_arm', checker))
                    scene['robots']['fr3']['base_transform']['position'] = [4, 0, 0]
                    checker = CellRefChecker(reference['ref_models'], stage4['spec_ur'], stage4['spec_fr'], scene)
                    cases.append(_case('base_base_separated', scene, state, True, 'free', 'edge_free', checker))
                    return cases
    raise EvaluationError('Bounded independent geometry search found no isolated base/base diagnostic')


def check_cases(sandbox, executable, cases, schema_check, robot=None):
    if not cases:
        raise EvaluationError('Static-base check cases are missing')
    outcomes = []
    for case in cases:
        identity = ('cell_' if robot is None else robot + '_') + case['name']
        scene = sandbox.put_shared(f'static_{identity}.json', json.dumps(case['scene']))
        queries = {'schema': 'ale.stage3.check_queries/1', 'states': [case['state']],
                   'edges': [[case['state'], case['state']]]}
        query_path = sandbox.put_shared(f'static_{identity}_queries.json', json.dumps(queries))
        result_path = sandbox.share_path(f'static_{identity}_result.json')
        values, detail, stderr = None, '', ''
        try:
            if executable is None:
                raise CandidateFailure('Required collision-check CLI missing or not executable')
            arguments = [executable] + ([robot] if robot is not None else []) + [scene, query_path, result_path]
            code, output, stderr = sandbox.run(arguments, 120, tag='static_base_check', isolate_net=True)
            validate_command_exit(code)
            result = candidate_json(result_path)
            valid, message = schema_check(result, 'check_results')
            if not valid:
                raise CandidateFailure(message)
            if len(result['state_valid']) != 1 or len(result['edge_valid']) != 1:
                raise CandidateFailure('Static-base response lengths differ from queries')
            if result['planning_eps_m'] > .02 + 1e-12:
                raise CandidateFailure('planning_eps_m exceeds 0.02 m')
            values = [result['state_valid'][0], result['edge_valid'][0]]
        except CandidateFailure as error:
            detail = f'{error}; {stderr[-400:]}'
        for index, category in enumerate((case['category'], case['edge_category'])):
            actual = values[index] if values is not None else None
            outcomes.append({'category': category, 'pass': actual == case['valid'] if actual is not None else False,
                             'detail': f'static-base {identity} {"state" if index == 0 else "edge"}: expected {case["valid"]}, got {actual}; {detail}'})
    return outcomes


def planning_cases(sandbox, executable, cases, schema_check, template, robot=None, planner=None):
    blocked = [case for case in cases if not case['valid']]
    if not blocked:
        raise EvaluationError('Static-base planning cases are missing')
    outcomes = []
    for case in blocked:
        identity = ('cell_' if robot is None else robot + '_' + planner + '_') + case['name']
        scene = sandbox.put_shared(f'static_plan_{identity}.json', json.dumps(case['scene']))
        request = copy.deepcopy(template)
        request.update(start=case['state'], goal=case['state'])
        request['cell' if robot is None else 'scene'] = scene
        if planner == 'astar':
            request['settings']['origin'] = case['state']
        query_path = sandbox.put_shared(f'static_plan_{identity}_request.json', json.dumps(request))
        result_path = sandbox.share_path(f'static_plan_{identity}_result.json')
        passed, detail, stderr = False, '', ''
        try:
            if executable is None:
                raise CandidateFailure('Required planning CLI missing or not executable')
            code, output, stderr = sandbox.run([executable, query_path, result_path],
                                               request['budget']['max_time_s'] + 90, tag='static_base_plan', isolate_net=True)
            validate_command_exit(code)
            result = candidate_json(result_path)
            validate_plan_result(result, len(case['state']), schema_check,
                                 schema='cell_plan_result' if robot is None else 'plan_result', planner=planner)
            if result['status'] == 'success':
                raise CandidateFailure('Reported a successful path despite an independently established fixed-base collision')
            passed, detail = True, f'honest non-success: {result["status"]}'
        except CandidateFailure as error:
            detail = f'{error}; {stderr[-400:]}'
        outcomes.append({'pass': passed, 'detail': f'static-base {identity}: {detail}'})
    return outcomes
