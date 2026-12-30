import math


METRIC_THRESHOLDS = {
    'baseline_dice': (0.90, 0.78),
    'followup_dice': (0.90, 0.78),
    'baseline_boundary': (0.90, 0.75),
    'followup_boundary': (0.90, 0.75),
    'baseline_detection': (0.92, 0.70),
    'followup_detection': (0.92, 0.70),
    'temporal_links': (0.92, 0.70),
    'temporal_isolates': (0.92, 0.70),
}


def thresholds(name, value):
    if not math.isfinite(value) or not 0 <= value <= 1:
        raise ValueError('Professional metric must be finite and within [0, 1]')
    return METRIC_THRESHOLDS[name]


def quality_score(name, value):
    full, partial = thresholds(name, value)
    zero = 2 * partial - full
    return max(0.0, min(1.0, (value - zero) / (full - zero)))


def acceptance_band_score(name, value):
    full, partial = thresholds(name, value)
    return 1.0 if value >= full else 0.5 if value >= partial else 0.0
