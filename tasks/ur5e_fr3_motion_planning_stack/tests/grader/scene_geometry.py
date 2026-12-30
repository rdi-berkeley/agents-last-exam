"""Rigid geometry checks shared by the single-robot and cell ROS probes."""
import itertools
import math

from common import CandidateFailure


def quat_xyzw_to_mat(first, second, third, scalar):
    values = (first, second, third, scalar)
    if not all(math.isfinite(value) for value in values):
        raise CandidateFailure('nonfinite scene orientation')
    norm = math.hypot(*values) or 1.0
    first, second, third, scalar = (value / norm for value in values)
    return [[1 - 2 * (second * second + third * third), 2 * (first * second - third * scalar), 2 * (first * third + second * scalar)],
            [2 * (first * second + third * scalar), 1 - 2 * (first * first + third * third), 2 * (second * third - first * scalar)],
            [2 * (first * third - second * scalar), 2 * (second * third + first * scalar), 1 - 2 * (first * first + second * second)]]


def pose_T(pose):
    position, orientation = pose.position, pose.orientation
    coordinates = [position.x, position.y, position.z]
    if not all(math.isfinite(value) for value in coordinates):
        raise CandidateFailure('nonfinite scene position')
    rotation = quat_xyzw_to_mat(orientation.x, orientation.y, orientation.z, orientation.w)
    return [row + [value] for row, value in zip(rotation, coordinates)] + [[0, 0, 0, 1]]


def matmul(left, right):
    return [[sum(left[row][axis] * right[axis][column] for axis in range(4))
             for column in range(4)] for row in range(4)]


def shape_spec(shape, margin=0):
    scalar, first, second, third = shape['pose']['quat_wxyz']
    dimensions = ([value + 2 * margin for value in shape['size']] if shape['type'] == 'box'
                  else [shape['length'] + 2 * margin, shape['radius'] + margin])
    return {'type': shape['type'], 'moveit_dimensions': dimensions,
            'position': shape['pose']['position'], 'R': quat_xyzw_to_mat(first, second, third, scalar)}


def collision_shapes(obj, frame, maximum):
    if obj.header.frame_id.lstrip('/') != frame:
        raise CandidateFailure(f'{obj.id}: frame {obj.header.frame_id!r}, expected {frame!r}')
    count = len(obj.primitives)
    if not 0 < count <= maximum or obj.meshes or obj.planes:
        raise CandidateFailure(f'{obj.id}: incorrect primitive count or additional mesh/plane geometry')
    if len(obj.primitive_poses) not in (0, count):
        raise CandidateFailure(f'{obj.id}: primitive pose count disagrees with geometry')
    transform = pose_T(obj.pose)
    shapes = []
    for index, primitive in enumerate(obj.primitives):
        kind = {1: 'box', 3: 'cylinder'}.get(primitive.type)
        dimensions = list(primitive.dimensions)
        size = {'box': 3, 'cylinder': 2}.get(kind)
        if size is None or len(dimensions) != size or any(not math.isfinite(value) or value <= 0 for value in dimensions):
            raise CandidateFailure(f'{obj.id}: incorrect primitive type or dimensions {dimensions}')
        placed = matmul(transform, pose_T(obj.primitive_poses[index])) if obj.primitive_poses else transform
        shapes.append({'type': kind, 'moveit_dimensions': dimensions,
                       'position': [row[3] for row in placed[:3]], 'R': [row[:3] for row in placed[:3]]})
    return shapes


def parallel_axis(left, right, tolerance):
    cross = [left[1] * right[2] - left[2] * right[1], left[2] * right[0] - left[0] * right[2],
             left[0] * right[1] - left[1] * right[0]]
    return math.sqrt(sum(value * value for value in cross)) <= tolerance


def same_shape(actual, expected, tolerance=1e-6):
    if actual['type'] != expected['type'] or math.dist(actual['position'], expected['position']) > tolerance:
        return False
    actual_dimensions, expected_dimensions = actual['moveit_dimensions'], expected['moveit_dimensions']
    actual_axes, expected_axes = list(zip(*actual['R'])), list(zip(*expected['R']))
    if actual['type'] == 'cylinder':
        return (all(abs(left - right) <= tolerance for left, right in zip(actual_dimensions, expected_dimensions))
                and parallel_axis(actual_axes[2], expected_axes[2], tolerance))
    return any(all(abs(actual_dimensions[axis] - expected_dimensions[other]) <= tolerance
                   and parallel_axis(actual_axes[axis], expected_axes[other], tolerance)
                   for axis, other in enumerate(order)) for order in itertools.permutations(range(3)))


def world_geometry_errors(objects, expected, frame):
    by_id = {obj.id: obj for obj in objects}
    errors = []
    if len(by_id) != len(objects):
        errors.append('duplicate world object ids')
    for specification in expected:
        name = specification['id']
        if name not in by_id:
            errors.append(f'{name}: missing world geometry')
            continue
        try:
            shape = collision_shapes(by_id[name], frame, 1)[0]
            if not same_shape(shape, specification):
                errors.append(f'{name}: type, dimensions, position or orientation differs')
        except CandidateFailure as error:
            errors.append(str(error))
    extra = set(by_id) - {item['id'] for item in expected}
    if extra:
        errors.append(f'unexpected world objects {sorted(extra)[:8]}')
    return errors


def attached_geometry_errors(attachments, link, expected, touch_prefix=None):
    selected = [attached for attached in attachments if attached.link_name == link]
    if not selected:
        return [f'tool not attached to {link}']
    if sum(len(attached.object.primitives) for attached in selected) != len(expected):
        return ['attached tool primitive count differs from declared shapes']
    errors, actual = [], []
    for attached in selected:
        try:
            actual.extend(collision_shapes(attached.object, link, len(expected)))
        except CandidateFailure as error:
            errors.append(str(error))
        if link not in attached.touch_links or (touch_prefix is not None
                and any(not name.startswith(touch_prefix) for name in attached.touch_links)):
            errors.append(f'attached tool has incorrect touch links for {link}')
    remaining = list(actual)
    for specification in expected:
        match = next((index for index, shape in enumerate(remaining) if same_shape(shape, specification)), None)
        if match is None:
            errors.append('attached tool type, dimensions, position or orientation differs')
        else:
            remaining.pop(match)
    return errors


def cell_scene_errors(cell, scene):
    expected = [dict(shape_spec(shape, float(cell['collision']['obstacle_margin'])), id=shape['id'])
                for shape in cell['obstacles']]
    errors = world_geometry_errors(scene.world.collision_objects, expected, 'world')
    tool = cell['tools']['ur5e']
    errors.extend(attached_geometry_errors(scene.robot_state.attached_collision_objects, 'ur_' + tool['link'],
                                          [shape_spec(shape) for shape in tool['shapes']], 'ur_'))
    return errors
