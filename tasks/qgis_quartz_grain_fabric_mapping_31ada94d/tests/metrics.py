import math


def normalized_axis(values):
    if all(value is None for value in values):
        return None
    if any(value is None for value in values):
        return None
    try:
        vector = tuple(float(value) for value in values)
    except (TypeError, ValueError, OverflowError):
        return None
    if not all(math.isfinite(value) for value in vector):
        return None
    length = math.sqrt(sum(value * value for value in vector))
    if not 0.98 <= length <= 1.02:
        return None
    return tuple(value / length for value in vector)


def axial_error(reference, observed):
    if observed is None:
        return None
    cosine = abs(sum(first * second for first, second in zip(reference, observed)))
    return math.degrees(math.acos(min(1.0, max(0.0, cosine))))


def qualifies(overlap, observed_size, reference_size):
    return 2 * overlap > max(observed_size, reference_size)


def inventory_exclusion(size, inside, outside):
    if not size or not inside:
        return "outside_analysis_footprint"
    if outside:
        return "clipped_at_analysis_footprint"
    if size < 64:
        return "less_than_64_cells"
    return None


def assign_pairs(pairs, reference_count, observed_count):
    used_reference = set()
    used_observed = set()
    matches = []
    for overlap, reference_id, observed_id, angle in sorted(
        pairs, key=lambda item: (-item[0], item[1], item[2])
    ):
        if reference_id in used_reference or observed_id in used_observed:
            continue
        used_reference.add(reference_id)
        used_observed.add(observed_id)
        matches.append({
            "reference_id": reference_id, "observed_id": observed_id,
            "overlap": overlap, "axis_error_deg": angle,
        })
    good_axes = sum(
        match["axis_error_deg"] is not None and match["axis_error_deg"] <= 15.0
        for match in matches
    )
    denominator = reference_count + observed_count
    return {
        "geometry_f1": 2 * len(matches) / denominator if denominator else 0.0,
        "geometry_with_axis_f1": 2 * good_axes / denominator if denominator else 0.0,
        "reference_grains": reference_count, "counted_prediction": observed_count,
        "matched_grains": len(matches), "matched_axes_within_tolerance": good_axes,
        "matches": matches,
    }


def scientific_score(geometry_f1, axis_f1):
    return 0.6 * geometry_f1 + 0.4 * axis_f1
