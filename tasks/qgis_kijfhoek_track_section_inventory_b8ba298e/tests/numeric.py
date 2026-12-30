import math


RATIO_ROUNDOFF = 1e-9


def unit_interval(value, label, roundoff=0.0):
    if not math.isfinite(value) or value < -roundoff or value > 1.0 + roundoff:
        raise ValueError(f'{label} must be finite and within [0, 1]; got {value!r}')
    return 0.0 if value < 0.0 else 1.0 if value > 1.0 else value


def length_ratio(covered, total, label):
    if not math.isfinite(covered) or covered < 0.0 or not math.isfinite(total) or total <= 0.0:
        raise ValueError(f'{label} requires finite nonnegative coverage and positive length')
    return unit_interval(covered / total, label, RATIO_ROUNDOFF)


def harmonic(precision, recall):
    precision = unit_interval(precision, 'precision')
    recall = unit_interval(recall, 'recall')
    result = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return unit_interval(result, 'F1')
