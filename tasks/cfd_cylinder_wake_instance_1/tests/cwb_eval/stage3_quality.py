import math

from .common import ramp


def effectiveness_credit(improvement, minimum):
    return ramp(-improvement, -2 * minimum, -minimum)


def refinement_credit(refined, twin, minimum):
    if not math.isfinite(refined) or not math.isfinite(twin):
        return 0.0
    retention = ramp(-refined / max(twin, minimum), -0.6, -0.2)
    return retention * effectiveness_credit(refined, minimum) * effectiveness_credit(twin, minimum)


def reproduction_credit(error, improvement, minimum):
    return ramp(error, 0.01, 0.05) * effectiveness_credit(improvement, minimum)
