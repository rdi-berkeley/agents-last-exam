from collections import defaultdict
import math


def unique_positions(pads):
    return sorted({(round(float(pad['x_mm']), 8), round(float(pad['y_mm']), 8)) for pad in pads})


def placement_comparison(native_pads, probe_pads):
    native = {pin: unique_positions(group if isinstance(group, list) else [group]) for pin, group in native_pads.items()}
    exported = defaultdict(list)
    for pad in probe_pads:
        exported[pad['pin']].append(pad)
    exported = {pin: unique_positions(group) for pin, group in exported.items()}
    missing = sorted(set(exported) - set(native))
    shared = sorted(set(exported) & set(native))
    anchors = [pin for pin in shared if len(native[pin]) == len(exported[pin]) == 1]
    if len(anchors) < 2:
        anchors = [pin for pin in shared if len(native[pin]) == len(exported[pin])]
    if not anchors:
        return {'match': False, 'missing_pins': missing[:40], 'error': 'No comparable native/export pad positions'}
    pairs = [(tuple(sum(point[axis] for point in native[pin]) / len(native[pin]) for axis in (0, 1)),
              tuple(sum(point[axis] for point in exported[pin]) / len(exported[pin]) for axis in (0, 1))) for pin in anchors]
    centers = [tuple(sum(pair[index][axis] for pair in pairs) / len(pairs) for axis in (0, 1)) for index in (0, 1)]
    alternatives = []
    for reflection in (1, -1):
        dot = cross = 0.0
        for source, target in pairs:
            source_x, source_y = source[0] - centers[0][0], reflection * (source[1] - centers[0][1])
            target_x, target_y = target[0] - centers[1][0], target[1] - centers[1][1]
            dot += source_x * target_x + source_y * target_y
            cross += source_x * target_y - source_y * target_x
        angle = math.atan2(cross, dot)
        errors = []
        for pin in shared:
            moved = []
            for position in native[pin]:
                source_x, source_y = position[0] - centers[0][0], reflection * (position[1] - centers[0][1])
                moved.append((source_x * math.cos(angle) - source_y * math.sin(angle) + centers[1][0],
                              source_x * math.sin(angle) + source_y * math.cos(angle) + centers[1][1]))
            targets = exported[pin]
            if len(moved) != len(targets) or any(min(math.dist(point, target) for target in targets) > 0.02 for point in moved) \
                    or any(min(math.dist(point, target) for point in moved) > 0.02 for target in targets):
                errors.append(pin)
        alternatives.append((errors, {'source_center_mm': centers[0], 'target_center_mm': centers[1],
                                     'angle_radians': angle, 'reflection': reflection}))
    errors, registration = min(alternatives, key=lambda item: len(item[0]))
    return {'match': not missing and not errors, 'missing_pins': missing[:40], 'missing_count': len(missing),
            'moved_pins': errors[:40], 'moved_count': len(errors),
            'compared_pad_count': sum(len(exported[pin]) for pin in shared), 'tolerance_mm': 0.02,
            'transform': registration,
            'registration': 'Rigid origin/rotation/axis normalized without scaling; distinct repeated-number pads preserved; identical per-layer positions deduplicated'}
