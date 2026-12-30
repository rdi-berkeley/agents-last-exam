NATIVE_CHECKS = ('mrb_scene', 'seg_nrrd', 'nifti', 'embedded_audit', 'mrb_table')


class CandidateError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise CandidateError(message)


def attempt(operation):
    try:
        result = operation()
    except CandidateError as error:
        return False, f'{type(error).__name__}: {error}'
    if type(result) is not bool:
        raise TypeError(f'Check returned {type(result).__name__}, expected bool')
    return result, 'Passed' if result else 'Content does not meet the contract'


def record_check(result, name, operation):
    passed, message = attempt(operation)
    result[name] = passed
    if not passed:
        result['errors'][name] = message


def validate_native_report(result):
    if not isinstance(result, dict) or result.get('healthy') is not True:
        raise RuntimeError('Native reviewer did not report successful completion')
    errors = result.get('errors')
    if not isinstance(errors, dict):
        raise RuntimeError('Native reviewer omitted its error map')
    for name in (*NATIVE_CHECKS, 'scene_loaded'):
        if name not in result or type(result[name]) is not bool:
            raise RuntimeError(f'Native reviewer omitted a boolean result: {name}')
        if not result[name] and (not isinstance(errors.get(name), str) or not errors[name]):
            raise RuntimeError(f'Native reviewer omitted the content-failure reason: {name}')
    if not result['scene_loaded'] and any(result[name] for name in ('mrb_scene', 'embedded_audit', 'mrb_table')):
        raise RuntimeError('Native reviewer reported scene checks without a loaded scene')
    return result
