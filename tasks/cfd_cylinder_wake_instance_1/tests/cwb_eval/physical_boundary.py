import math
import re

import numpy as np

from .dictionaries import tokens


NUMBER = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?"


def numbers(text):
    return [float(value) for value in re.findall(NUMBER, text or "")]


def entries(text):
    stream = [value for value, quoted in tokens(text or "")]
    if stream[:1] == ["{"]:
        stream = stream[1:-1]
    result = {}
    index = 0
    while index < len(stream):
        key = stream[index]
        index += 1
        start = index
        depth = 0
        while index < len(stream):
            value = stream[index]
            depth += int(value in ("{", "(")) - int(value in ("}", ")"))
            index += 1
            if depth == 0 and (value == ";" or value == "}"):
                break
        result[key] = " ".join(stream[start:index]).rstrip("; ")
    return result


def rotation_points(text, coefficients=None):
    text = (text or "").strip().rstrip(";")
    if text.startswith("{"):
        settings = entries(text)
        kind = settings.get("type")
        payload = settings.get("values", settings.get("value", ""))
    else:
        match = re.match(r"(constant|table)\b(.*)", text, re.S)
        if match:
            kind, payload = match.groups()
            settings = entries(coefficients or "")
            payload = payload.strip() or settings.get("values", settings.get("value", ""))
        elif re.fullmatch(NUMBER, text):
            kind, payload, settings = "constant", text, {}
        else:
            raise ValueError("unsupported or missing angular-velocity function")
    if kind == "constant":
        if not re.fullmatch(NUMBER, payload.strip()):
            raise ValueError("invalid constant angular velocity")
        return np.array([[0.0, float(payload)]])
    if kind != "table" or settings.get("interpolationScheme", "linear") != "linear":
        raise ValueError("angular velocity must have the prescribed piecewise-linear history")
    if settings.get("outOfBounds", "clamp") not in ("clamp", "warn"):
        raise ValueError("angular velocity must remain zero after startup")
    pairs = re.findall(r"\(\s*(" + NUMBER + r")\s+(" + NUMBER + r")\s*\)", payload)
    points = np.asarray(pairs, dtype=float)
    if points.ndim != 2 or points.shape[1] != 2 or not len(points) or not np.isfinite(points).all():
        raise ValueError("invalid angular-velocity table")
    if np.any(np.diff(points[:, 0]) <= 0):
        raise ValueError("angular-velocity times must strictly increase")
    return points


def wall_errors(read, cfg, kick):
    names = cfg["geometry"]["patches"]
    cylinder = f"boundaryField/{names['cylinder']}"
    errors = []
    pressure = read("0/p", cylinder + "/type")
    gradient = numbers(read("0/p", cylinder + "/gradient")) if pressure == "fixedGradient" else []
    if pressure != "zeroGradient" and not (pressure == "fixedGradient" and gradient and all(value == 0 for value in gradient)):
        errors.append("cylinder pressure must have zero normal gradient")
    kind = read("0/U", cylinder + "/type")
    if kind in ("noSlip", "fixedValue", "uniformFixedValue"):
        if kick:
            errors.append("unsteady cylinder is missing the prescribed startup rotation")
        elif kind != "noSlip":
            value = read("0/U", cylinder + ("/uniformValue" if kind == "uniformFixedValue" else "/value"))
            vectors = re.findall(r"\(\s*(" + NUMBER + r")\s+(" + NUMBER + r")\s+(" + NUMBER + r")\s*\)", value or "")
            if not vectors or any(float(component) != 0 for vector in vectors for component in vector):
                errors.append("steady cylinder velocity must be zero")
        return errors
    if kind != "rotatingWallVelocity":
        return errors + ["cylinder velocity condition is outside the uncontrolled protocol"]
    origin = numbers(read("0/U", cylinder + "/origin"))
    axis = numbers(read("0/U", cylinder + "/axis"))
    center = cfg["geometry"]["center"]
    if len(origin) != 3 or not all(math.isfinite(value) for value in origin) or max(abs(origin[index] - center[index]) for index in (0, 1)) > 1e-9:
        errors.append("rotation axis must pass through the cylinder center")
    if len(axis) != 3 or not all(math.isfinite(value) for value in axis) or axis[2] == 0 or max(abs(axis[0]), abs(axis[1])) > 1e-9 * abs(axis[2]):
        return errors + ["rotation axis must be parallel to z"]
    try:
        points = rotation_points(read("0/U", cylinder + "/omega"), read("0/U", cylinder + "/omegaCoeffs"))
    except ValueError as error:
        return errors + [str(error)]
    end = 2 * cfg["physics"]["D"] / cfg["physics"]["U_ref"]
    peak = cfg["physics"]["U_ref"] / cfg["physics"]["D"] if kick else 0.0
    sample_times = np.unique(np.r_[0.0, end / 2, end, points[points[:, 0] >= 0, 0]])
    expected = peak * np.maximum(0, 1 - np.abs(sample_times - end / 2) / (end / 2))
    actual = np.interp(sample_times, points[:, 0], points[:, 1]) * math.copysign(1, axis[2])
    if np.max(np.abs(actual - expected)) > 1e-7 * max(1, peak) or abs(points[-1, 1]) > 1e-9:
        errors.append("angular-velocity history is not the prescribed startup triangle followed by zero" if kick else "steady cylinder must not rotate")
    return errors
