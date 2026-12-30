import math


def divider_envelope(upper_ohms, lower_ohms, upper_tolerance=0.01, lower_tolerance=0.01):
    values = (upper_ohms, lower_ohms, upper_tolerance, lower_tolerance)
    if not all(math.isfinite(value) for value in values):
        raise ValueError("Divider parameters must be finite")
    if min(upper_ohms, lower_ohms) <= 0:
        raise ValueError("Divider resistances must be positive")
    if not all(0 <= tolerance < 1 for tolerance in (upper_tolerance, lower_tolerance)):
        raise ValueError("Resistor tolerance must be a fraction in [0, 1)")
    upper_low = upper_ohms * (1 - upper_tolerance)
    upper_high = upper_ohms * (1 + upper_tolerance)
    lower_low = lower_ohms * (1 - lower_tolerance)
    lower_high = lower_ohms * (1 + lower_tolerance)
    unloaded_min = 4.75 * lower_low / (upper_high + lower_low)
    unloaded_max = 5.25 * lower_high / (upper_low + lower_high)
    loading_bound = 30e-6 * upper_high * lower_high / (upper_high + lower_high)
    return {
        "nominal_v": 5 * lower_ohms / (upper_ohms + lower_ohms),
        "unloaded_min_v": unloaded_min,
        "unloaded_max_v": unloaded_max,
        "loaded_min_v": unloaded_min - loading_bound,
        "loaded_max_v": unloaded_max + loading_bound,
    }


def passes_unloaded_screen(bounds):
    return bounds["unloaded_min_v"] >= 1.7 and bounds["unloaded_max_v"] <= 3.6


def electrical_context():
    rows = []
    for lower in (1000, 8200, 9100, 10000, 20000):
        bounds = divider_envelope(5100, lower)
        rows.append(
            f"R94=5100 ohm, R90={lower} ohm, both +/-1%: "
            f"nominal {bounds['nominal_v']:.6f} V; unloaded "
            f"{bounds['unloaded_min_v']:.6f}..{bounds['unloaded_max_v']:.6f} V; "
            f"common unloaded screen passes: {passes_unloaded_screen(bounds)}."
        )
    return (
        "Common desk-review electrical assessment: HUB_5V -> R94 -> "
        "HUB_VBUS_SENSE/U10.36 -> R90 -> GND. Initially R94=5.1k and R90=20k, both 1%. "
        "VBUS supply 4.75..5.25 V; rising threshold 1.7 V; input operating ceiling "
        "3.6 V. For a resistive divider V=Vsupply*R90/(R94+R90). "
        "The first-order screen checks the unloaded supply/tolerance envelope "
        "against those limits for EVERY proposal, not just non-reference values. "
        "This is a desk repair specification, not a worst-case production "
        "qualification. The expert B item asks for the correct value and position "
        "compared with the initial assignment, not a candidate-written margin "
        "calculation. These code-computed examples check submitted circuit values "
        "independently; they are neither a whitelist nor missing candidate evidence.\n"
        + "\n".join(rows)
        + "\nUse the candidate's actual circuit and stated tolerances when different. "
        "If unchanged or unstated, use the supplied 5.1k upper leg and 1% parts. "
        "An electrically equivalent supported design may establish suitability "
        "by another valid analysis. Evaluate any concrete loading or operating "
        "conditions in the submission consistently for ALL values. A conservative "
        "signed +/-30 microampere leakage envelope is a diagnostic, not a separate "
        "acceptance gate: its excess alone does not establish failure of ANY "
        "proposal, nor does its absence from the report justify half credit. "
        "Conversely, a demonstrated material voltage violation, inability to "
        "detect VBUS, or wrong topology must not be excused by matching a reference "
        "value. No value receives an identity-based exemption."
    )
