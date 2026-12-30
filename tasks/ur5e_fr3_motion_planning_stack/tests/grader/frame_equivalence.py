import math
import xml.etree.ElementTree as ET

from common import EvaluationError


IDENTITY = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))


def product(left, right):
    return tuple(tuple(sum(left[row][axis] * right[axis][column] for axis in range(3))
                       for column in range(3)) for row in range(3))


def rotate(rotation, position):
    return tuple(sum(rotation[row][axis] * position[axis] for axis in range(3)) for row in range(3))


def quaternion_rotation(values):
    norm = math.sqrt(sum(value * value for value in values))
    if len(values) != 4 or not math.isfinite(norm) or norm <= 0:
        raise EvaluationError('Invalid quaternion in trusted public-model MJCF')
    scalar, first, second, third = (value / norm for value in values)
    return ((1 - 2 * (second * second + third * third), 2 * (first * second - scalar * third), 2 * (first * third + scalar * second)),
            (2 * (first * second + scalar * third), 1 - 2 * (first * first + third * third), 2 * (second * third - scalar * first)),
            (2 * (first * third - scalar * second), 2 * (second * third + scalar * first), 1 - 2 * (first * first + second * second)))


def fixed_frames(path):
    try:
        root = ET.parse(path).getroot()
        frames = {}

        def visit(parent, group, position, rotation):
            for body in parent.findall('body'):
                name = body.attrib['name']
                local_position = tuple(float(value) for value in body.get('pos', '0 0 0').split())
                if len(local_position) != 3 or not all(math.isfinite(value) for value in local_position):
                    raise EvaluationError(f'Invalid public-model translation: {name}')
                if any(key in body.attrib for key in ('euler', 'axisangle', 'xyaxes', 'zaxis')):
                    raise EvaluationError(f'Unsupported trusted public-model orientation: {name}')
                local_rotation = quaternion_rotation(tuple(float(value) for value in body.get('quat', '1 0 0 0').split()))
                displaced = rotate(rotation, local_position)
                translated = tuple(value + offset for value, offset in zip(position, displaced))
                transformed = product(rotation, local_rotation)
                body_group = name if body.find('joint') is not None or body.find('freejoint') is not None else group
                frames[name] = (body_group, translated, transformed)
                for site in body.findall('site'):
                    site_position = tuple(float(value) for value in site.get('pos', '0 0 0').split())
                    site_rotation = quaternion_rotation(tuple(float(value) for value in site.get('quat', '1 0 0 0').split()))
                    frames[site.attrib['name']] = (body_group, tuple(value + offset for value, offset in zip(
                        translated, rotate(transformed, site_position))), product(transformed, site_rotation))
                visit(body, body_group, translated, transformed)

        visit(root.find('worldbody'), 'world', (0.0, 0.0, 0.0), IDENTITY)
        return frames
    except EvaluationError:
        raise
    except (OSError, ET.ParseError, KeyError, TypeError, ValueError, AttributeError) as error:
        raise EvaluationError(f'Cannot inspect trusted public-model frames {path}: {error}') from error


def equivalent_frame(frames, actual, expected, tolerance=1e-9):
    if expected not in frames:
        raise EvaluationError(f'Expected public frame missing from trusted model: {expected}')
    if not isinstance(actual, str) or actual not in frames:
        return False
    actual_group, actual_position, actual_rotation = frames[actual]
    expected_group, expected_position, expected_rotation = frames[expected]
    return (actual_group == expected_group
            and max(abs(left - right) for left, right in zip(actual_position, expected_position)) <= tolerance
            and max(abs(left - right) for actual_row, expected_row in zip(actual_rotation, expected_rotation)
                    for left, right in zip(actual_row, expected_row)) <= tolerance)
