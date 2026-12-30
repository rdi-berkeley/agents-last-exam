CHECK_KEYS = frozenset(('standalone_mask_equal', 'ct_equal', 'initial_empty',
                        'scene_mask_equal', 'self_contained', 'scene'))
SELF_CHECK_KEYS = frozenset(('valid_shared_layer_masks', 'different_count', 'displaced_same_count',
    'wrong_segment_name', 'extra_segment_id', 'identity_transform_preserves_masks',
    'transformed_segmentation', 'compensating_transform_preserves_world_masks', 'transformed_ct',
    'fractional_voxel_lattice', 'resampled_voxel_lattice', 'changed_ct_samples', 'changed_ct_affine',
    'missing_ct_image', 'missing_ct_scalars', 'cropped_raw_serialization', 'nonempty_initial',
    'restored_valid_state'))


class BadArtifact(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise BadArtifact(message)


def capture(check, errors, name):
    try:
        result = check()
        if type(result) is not bool:
            raise TypeError('Native check did not return a boolean: ' + name)
        return result
    except BadArtifact as error:
        errors[name] = str(error)
        return False


def validate_receipt(receipt, expected_hashes, require_self_checks=False):
    if type(receipt) is not dict:
        raise RuntimeError('Native receipt must be an object')
    if 'fatal' in receipt:
        raise RuntimeError('Native inspection tool failure:\n' + str(receipt['fatal']))
    if set(receipt) != {'checks', 'errors', 'slicer_version', 'sha256'}:
        raise RuntimeError('Native receipt has missing or unexpected fields')
    checks = receipt['checks']
    if (type(checks) is not dict or not CHECK_KEYS <= checks.keys()
            or set(checks) - CHECK_KEYS - {'native_self_checks'}
            or any(type(checks[key]) is not bool for key in CHECK_KEYS)):
        raise RuntimeError('Native receipt requires complete boolean checks')
    expected_scene = all(checks[key] for key in ('ct_equal', 'initial_empty', 'scene_mask_equal', 'self_contained'))
    if checks['scene'] != expected_scene:
        raise RuntimeError('Native receipt scene result contradicts component checks')
    errors = receipt['errors']
    if (type(errors) is not dict or set(errors) - {'standalone', 'scene', 'initial', 'final'}
            or any(type(value) is not str or not value for value in errors.values())):
        raise RuntimeError('Native receipt has invalid diagnostics')
    for name, key in (('standalone', 'standalone_mask_equal'), ('scene', 'scene'),
                      ('initial', 'initial_empty'), ('final', 'scene_mask_equal')):
        if name in errors and checks[key]:
            raise RuntimeError('Native receipt diagnostic contradicts its check: ' + name)
    if require_self_checks and all(checks[key] for key in CHECK_KEYS) and 'native_self_checks' not in checks:
        raise RuntimeError('Reference native receipt omits self-checks')
    if 'native_self_checks' in checks:
        self_checks = checks['native_self_checks']
        if (type(self_checks) is not dict or set(self_checks) != SELF_CHECK_KEYS
                or any(type(value) is not bool or not value for value in self_checks.values())):
            raise RuntimeError('Native self-check receipt is incomplete or unsuccessful')
    if receipt['slicer_version'] != '5.12.4' or receipt['sha256'] != expected_hashes:
        raise RuntimeError('Native receipt is not bound to these deliverables and installed tool')
    return receipt
