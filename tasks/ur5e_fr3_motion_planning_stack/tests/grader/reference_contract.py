import math
from pathlib import Path

from common import EvaluationError, required_json


def require_fields(document, fields, location):
    if not isinstance(document, dict):
        raise EvaluationError(f'{location}: required reference object is not an object')
    for key, kind in fields.items():
        if key not in document or not isinstance(document[key], kind):
            raise EvaluationError(f'{location}.{key}: missing or invalid required reference field')
        if isinstance(document[key], (list, dict, str)) and not document[key]:
            raise EvaluationError(f'{location}.{key}: empty required reference field')


def finite_reference(value, location):
    if isinstance(value, float) and not math.isfinite(value):
        raise EvaluationError(f'{location}: nonfinite reference value')
    if isinstance(value, dict):
        for key, child in value.items():
            finite_reference(child, f'{location}.{key}')
    elif isinstance(value, list):
        for index, child in enumerate(value):
            finite_reference(child, f'{location}[{index}]')


def robot_spec(document, location):
    require_fields(document, {'arm_joints': list, 'model_id': str, 'lower': list, 'upper': list,
                              'acm_disabled': list}, location)
    count = len(document['arm_joints'])
    if len(document['lower']) != count or len(document['upper']) != count:
        raise EvaluationError(f'{location}: inconsistent reference bounds')


def _validate_reference(directory):
    root = Path(directory)
    names = ('stage1', 'stage1_probe', 'stage2', 'stage2_real', 'stage3', 'stage3_moveit', 'stage4')
    documents = {name: required_json(root / f'{name}.json') for name in names}
    for name, document in documents.items():
        if not isinstance(document, dict):
            raise EvaluationError(f'{name}: required reference is not an object')
        finite_reference(document, name)
    require_fields(documents['stage1'], {'robots': dict, 'setup_env': dict, 'pinned_commits': dict,
                                         'manifest_required_packages': list}, 'stage1')
    require_fields(documents['stage2'], {'robots': dict, 'evidence': dict, 'synthetic': list}, 'stage2')
    require_fields(documents['stage2_real'], {'robots': dict}, 'stage2_real')
    require_fields(documents['stage3'], {'robots': dict, 'scenes': list, 'check_states': dict, 'planner_api': list,
                                        'robot_planning': list, 'benchmark': dict, 'mujoco_scene_ids': list}, 'stage3')
    require_fields(documents['stage4'], {'cells': list, 'joint_names': list, 'spec_ur': dict, 'spec_fr': dict,
                                        'category_weights': dict, 'edge_category_weights': dict}, 'stage4')
    for robot, count in (('ur5e', 6), ('fr3', 7)):
        for stage in ('stage1', 'stage2', 'stage2_real', 'stage3'):
            require_fields(documents[stage]['robots'], {robot: dict}, stage + '.robots')
            specification = documents[stage]['robots'][robot]
            require_fields(specification, {'arm_joints': list}, f'{stage}.robots.{robot}')
            if len(specification['arm_joints']) != count:
                raise EvaluationError(f'{stage}.robots.{robot}: wrong reference joint count')
        require_fields(documents['stage1']['robots'][robot],
                       dict(base_frame=str, ee_frame=str, planning_group=str, limits=dict), f'stage1.robots.{robot}')
        require_fields(documents['stage2']['robots'][robot],
                       dict(base_body=str, ee_body=str, fk_cases=list, dyn_cases=list, law_cases=list,
                            hard_limits=dict, effort=list, velocity=list, holds=list, tracks=list), f'stage2.robots.{robot}')
        require_fields(documents['stage3']['robots'][robot],
                       dict(base_body=str, ee_bodies=list, lower=list, upper=list, ref_spec=dict), f'stage3.robots.{robot}')
        robot_spec(documents['stage3']['robots'][robot]['ref_spec'], f'stage3.robots.{robot}.ref_spec')
        actual = documents['stage2_real']['robots'][robot]
        require_fields(actual, dict(id_tolerance=dict, prediction_nrmse=(list, float, int), thresholds=dict,
                                    holds=list, tracks=list, fast_tracks=list, hard_tracks=list), f'stage2_real.robots.{robot}')
        require_fields(actual['id_tolerance'], dict.fromkeys(
            ('payload_mass_rel', 'payload_com_m', 'coulomb_rel', 'viscous_rel'), (int, float)),
            f'stage2_real.robots.{robot}.id_tolerance')
        truth = required_json(root / 'true_plant' / f'{robot}.json')
        require_fields(truth, dict(payload=dict, coulomb=list, viscous=list, delay_ticks=int), f'true_plant.{robot}')
        require_fields(truth['payload'], dict(frame=str, mass=(int, float), com=list), f'true_plant.{robot}.payload')
        finite_reference(truth, f'true_plant.{robot}')
        require_fields(documents['stage1_probe'], {robot: dict}, 'stage1_probe')
        require_fields(documents['stage3_moveit'], {robot: dict}, 'stage3_moveit')
        for collection in ('holds', 'tracks', 'fast_tracks', 'hard_tracks'):
            for index, case in enumerate(actual[collection]):
                fields = dict(name=str, target=list, q0=list, duration=(int, float)) if collection == 'holds' else dict(
                    name=str, waypoints=list, durations=list, hold_after=(int, float))
                if collection == 'hard_tracks':
                    fields['target_rms_rad'] = (int, float)
                require_fields(case, fields, f'stage2_real.robots.{robot}.{collection}[{index}]')
    for key in ('spec_ur', 'spec_fr'):
        robot_spec(documents['stage4'][key], f'stage4.{key}')
    files = [scene['file'] for scene in documents['stage3']['scenes']]
    for index, cell in enumerate(documents['stage4']['cells']):
        require_fields(cell, dict(cell_id=str, cell_file=str, fk_cases=list, states=list, labels=list,
                                  categories=list, edges=list, edge_labels=list), f'stage4.cells[{index}]')
        files.append(cell['cell_file'])
    for relative in files:
        scene = required_json(root / relative)
        require_fields(scene, dict(robots=dict, tools=dict, collision=dict, obstacles=list), relative)
        finite_reference(scene, relative)
    return documents


def validate_reference(directory):
    try:
        return _validate_reference(directory)
    except EvaluationError:
        raise
    except Exception as error:
        raise EvaluationError(f'Invalid private evaluator configuration: {type(error).__name__}: {error}') from error
