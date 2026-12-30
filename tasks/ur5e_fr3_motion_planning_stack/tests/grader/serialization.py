"""Identity comparisons at MuJoCo 3.14's six-significant-digit XML precision."""
import math


def rounding_bound(value):
    magnitude = abs(float(value))
    if magnitude == 0:
        return 0.0
    if not math.isfinite(magnitude):
        return float('nan')
    return 0.5 * 10.0 ** (math.floor(math.log10(magnitude)) - 5)


def serialized_number_equal(actual, expected, absolute=1e-9, relative=1e-6):
    actual, expected = float(actual), float(expected)
    if not math.isfinite(actual) or not math.isfinite(expected):
        return False
    scale = max(abs(actual), abs(expected))
    rounding = min(rounding_bound(actual), rounding_bound(expected))
    tolerance = max(absolute + relative * scale, rounding + 1e-14 * scale)
    return abs(actual - expected) <= tolerance


def product_rounding_bound(factors):
    magnitudes = [abs(float(value)) for value in factors]
    return math.prod(value + rounding_bound(value) for value in magnitudes) - math.prod(magnitudes)


def serialized_product_equal(factors, expected):
    product = math.prod(float(value) for value in factors)
    if not math.isfinite(product) or not math.isfinite(expected):
        return False
    tolerance = max(1e-6 * abs(expected), product_rounding_bound(factors)) + 1e-14 * abs(expected)
    return abs(product - expected) <= tolerance
