"""Continuous rewards and the separate, unchanged scientific qualification rule."""
import math

from contract import LABELS


DICE_WEIGHTS = (7, 14, 7)
FORMAT_KEYS = ('nifti_grid', 'editable_scene', 'nrrd_exchange', 'reports', 'segment_order')


def overlap_credit(value, zero, full):
    if not math.isfinite(value) or not 0 <= value <= 1:
        raise ValueError('Internally computed overlap must be finite and in [0, 1]')
    if value <= zero:
        return 0.0
    if value >= full:
        return 1.0
    return (value - zero) / (full - zero)


def area_credit(value):
    if value is None:
        return 0.0
    if not math.isfinite(value) or value < 0:
        raise ValueError('Internally computed relative area error must be finite and nonnegative')
    if value <= .14:
        return 1.0
    if value >= .56:
        return 0.0
    return (.56 - value) / (.56 - .14)


def professional_scores(metrics):
    interfaces = [metrics['interfaces'][name] for name in ('horizontal', 'oblique')]
    return {
        'lobe_dice': sum(weight * overlap_credit(metrics['dice'][name], .75, .93)
                         for weight, name in zip(DICE_WEIGHTS, LABELS.values())) / 28,
        'interface_localization': sum(overlap_credit(row['face_match_within_3mm'], .34, .86)
                                      if row['candidate_face_count'] else 0.0
                                      for row in interfaces) / 2,
        'directional_area': sum(area_credit(row['orientation_area_l1_relative'])
                                if row['candidate_face_count'] else 0.0
                                for row in interfaces) / 2,
    }


def qualification_points(metrics, scores):
    def overlap_anchor(value, full, half):
        return 1.0 if value >= full else .5 if value >= half else 0.0

    def area_anchor(value):
        return 0.0 if value is None else 1.0 if value <= .14 else .5 if value <= .35 else 0.0

    professional_scores(metrics)
    points = sum(weight * overlap_anchor(metrics['dice'][name], .93, .84)
                 for weight, name in zip(DICE_WEIGHTS, LABELS.values()))
    for name in ('horizontal', 'oblique'):
        row = metrics['interfaces'][name]
        if row['candidate_face_count']:
            points += 16 * overlap_anchor(row['face_match_within_3mm'], .86, .60)
            points += 10 * area_anchor(row['orientation_area_l1_relative'])
    return points + sum(scores[name] * weight for name, weight in
                        (('nifti_grid', 4), ('editable_scene', 7), ('nrrd_exchange', 4), ('reports', 5)))


def work_product_pass(metrics, scores, all_labels_present):
    return bool(all_labels_present and qualification_points(metrics, scores) >= 85
                and all(scores[name] == 1 for name in FORMAT_KEYS)
                and all(metrics['dice'][name] >= .84 for name in LABELS.values())
                and all(metrics['interfaces'][name]['candidate_face_count'] > 0
                        and metrics['interfaces'][name]['face_match_within_3mm'] >= .60
                        for name in ('horizontal', 'oblique')))
