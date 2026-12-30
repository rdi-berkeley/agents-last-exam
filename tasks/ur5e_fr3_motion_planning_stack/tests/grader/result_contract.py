from benchmark_checks import finite_tree, path_values
from common import CandidateFailure
from planning_contract import finite_number


def validate_plan_result(result, dimension, schema_ok, schema='plan_result', planner=None):
    finite_tree(result)
    valid, reason = schema_ok(result, schema)
    if not valid:
        raise CandidateFailure(reason)
    if planner is not None and result['planner'] != planner:
        raise CandidateFailure('result planner differs from request')
    for field in ('planning_time_s', 'path_cost', 'start_error_rad', 'goal_error_rad'):
        value = result.get(field)
        if value is not None and not finite_number(value):
            raise CandidateFailure(f'{field} must be representable as a finite number')
    points = result['path']
    if result['status'] == 'success':
        path_values(points, dimension)
        if result['path_cost'] is None:
            raise CandidateFailure('successful result has no path cost')
    elif points:
        for point in points:
            path_values([point, point], dimension)
    return result
