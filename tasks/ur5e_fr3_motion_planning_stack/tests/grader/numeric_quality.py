import math

from common import EvaluationError


def residual_quality(error, tolerance, decay_span=None):
    tolerance = float(tolerance)
    span = tolerance if decay_span is None else float(decay_span)
    if not math.isfinite(tolerance) or tolerance < 0 or not math.isfinite(span) or span <= 0:
        raise EvaluationError(f'Invalid numeric quality policy: tolerance={tolerance}, span={span}')
    error = float(error)
    if not math.isfinite(error) or error < 0:
        return 0.0, False
    success = error <= tolerance
    return (1.0 if success else max(0.0, 1.0 - (error - tolerance) / span)), success


def combined_quality(errors, tolerances, gated=False):
    if not errors or len(errors) != len(tolerances):
        raise EvaluationError('Numeric quality requires paired nonempty errors and tolerances')
    outcomes = [residual_quality(error, tolerance) for error, tolerance in zip(errors, tolerances)]
    return (0.0, False) if gated else (min(value for value, success in outcomes), all(success for value, success in outcomes))


def aggressive_quality(error, target, gated=False):
    target = float(target)
    if not math.isfinite(target) or target <= 0:
        raise EvaluationError(f'Invalid aggressive-track target: {target}')
    error = float(error)
    if gated or not math.isfinite(error) or error < 0:
        return 0.0, False
    return (1.0 if error <= target else (target / error) ** 2), error <= target
