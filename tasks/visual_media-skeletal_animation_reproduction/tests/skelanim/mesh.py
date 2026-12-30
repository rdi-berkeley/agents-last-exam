"""Indexed surface identity and evidence of changing, non-rigid skin deformation."""

from collections import Counter
from pathlib import Path

import numpy as np

MIN_DISTANCE_CHANGE = 0.005
MIN_AFFECTED_FRACTION = 0.02


def obj_faces(path: Path) -> list[list[int]]:
    return [[int(token.split('/')[0]) - 1 for token in row.split()[1:]]
            for row in path.read_text().splitlines() if row.startswith('f ')]


def edges(face):
    return [tuple(sorted(pair)) for pair in zip(face, face[1:] + face[:1])]


def same_surface(candidate, expected) -> bool:
    """Ignore winding, polygon order and triangulation of the OBJ's n-gon."""
    remaining = Counter(tuple(sorted(edges(face))) for face in candidate)
    subdivided = []
    for face in expected:
        key = tuple(sorted(edges(face)))
        if remaining[key]:
            remaining[key] -= 1
        elif len(face) > 3:
            subdivided.append(face)
        else:
            return False
    for face in subdivided:
        corners = set(face)
        triangles = [key for key in remaining.elements() if len(key) == 3
                     and all(vertex in corners for pair in key for vertex in pair)]
        if len(triangles) != len(face) - 2:
            return False
        counts = Counter(pair for triangle in triangles for pair in triangle)
        counts.subtract(edges(face))
        if any(count not in (0, 2) for count in counts.values()):
            return False
        remaining.subtract(triangles)
    return not any(remaining.values())


def skin_motion(bound: np.ndarray, unbound: np.ndarray, isolated: np.ndarray, height: float) -> dict:
    """Compare changes in pair distances with and without the rig's group modifiers.

    Distances remove translation and rotation. Divide out common scale relative to
    the first sample. Require both actual shape change and change not explained by
    the unbound mesh. The group modifiers must also articulate fixed base geometry:
    a static pose applied to a moving shape key is not skeletal animation. A median
    over partners prevents one stray vertex from making all others look articulated.
    """
    partners = np.linspace(0, bound.shape[1] - 1, min(64, bound.shape[1]), dtype=int)

    def distances(pose):
        return np.linalg.norm(pose[:, None] - pose[partners], axis=-1) / height

    def change(pose, base):
        current = distances(pose)
        valid = base > 1e-6
        scale = np.median(current[valid] / base[valid]) if valid.any() else 1.0
        return current / max(scale, 1e-6) - base

    initial, initial_off, initial_skin = distances(bound[0]), distances(unbound[0]), distances(isolated[0])
    fractions = []
    for posed, off, skin in zip(bound[1:], unbound[1:], isolated[1:]):
        actual = change(posed, initial)
        attributable = actual - change(off, initial_off)
        signal = np.minimum(np.abs(actual), np.abs(attributable))
        signal = np.minimum(signal, np.abs(change(skin, initial_skin)))
        fractions.append(float(np.mean(np.median(signal, axis=1) >= MIN_DISTANCE_CHANGE)))
    peak = max(fractions, default=0.0)
    return {"articulated": peak >= MIN_AFFECTED_FRACTION, "peak_affected_fraction": peak,
            "affected_fractions": [0.0, *fractions], "minimum_fraction": MIN_AFFECTED_FRACTION,
            "minimum_change_in_heights": MIN_DISTANCE_CHANGE}
