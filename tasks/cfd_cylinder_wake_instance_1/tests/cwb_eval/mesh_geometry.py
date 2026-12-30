"""Observe the regenerated ASCII polyMesh independently of submitted metadata."""
from __future__ import annotations

import re

import numpy as np

from cwbench.errors import CandidateDataError
from cwbench.mesh import ogrid_parameters


def counted_list(path):
    if not path.is_file() or path.stat().st_size > 128 * 1024**2:
        raise CandidateDataError(f"missing or oversized mesh file: {path.name}")
    text = path.read_text()
    text = re.sub(r"/\*.*?\*/|//[^\n]*", "", text, flags=re.S)
    header = re.match(r"\s*FoamFile\s*\{([^{}]*)\}", text)
    if header is None or not re.search(r"\bformat\s+ascii\s*;", header[1]):
        raise CandidateDataError(f"mesh file is not normalized ASCII: {path.name}")
    body = re.fullmatch(r"\s*(\d+)\s*\((.*)\)\s*", text[header.end():], flags=re.S)
    if body is None:
        raise CandidateDataError(f"malformed mesh list: {path.name}")
    return int(body[1]), body[2]


def inspect_geometry(case, cfg, cells):
    directory = case / "constant/polyMesh"
    point_count, point_body = counted_list(directory / "points")
    points = np.fromstring(point_body.translate(str.maketrans({"(": " ", ")": " "})), sep=" ")
    if points.size != 3 * point_count or not np.all(np.isfinite(points)):
        raise CandidateDataError("malformed mesh points")
    points = points.reshape(-1, 3)
    face_count, face_body = counted_list(directory / "faces")
    faces = []
    for match in re.finditer(r"(\d+)\s*\(([^()]*)\)", face_body):
        indices = np.fromstring(match[2], sep=" ", dtype=int)
        if int(match[1]) != 4 or indices.size != 4 or np.any(indices < 0) or np.any(indices >= point_count):
            raise CandidateDataError("invalid O-grid face")
        faces.append(indices)
    if len(faces) != face_count:
        raise CandidateDataError("malformed mesh faces")
    faces = np.array(faces)
    patch_count, patch_body = counted_list(directory / "boundary")
    patches = {}
    for match in re.finditer(r'([\w."]+)\s*\{([^{}]*)\}', patch_body):
        values = {}
        for field in ("type", "nFaces", "startFace"):
            entry = re.search(r"\b" + field + r"\s+(\w+)\s*;", match[2])
            if entry is None:
                raise CandidateDataError("incomplete mesh boundary")
            values[field] = entry[1] if field == "type" else int(entry[1])
        patches[match[1].strip('"')] = values
    if len(patches) != patch_count:
        raise CandidateDataError("malformed mesh boundary")

    expected = ogrid_parameters(cfg)
    geometry = cfg["geometry"]
    names = geometry["patches"]
    radius = float(cfg["physics"]["D"]) / 2
    outer_radius = float(geometry["far_field_radius"])
    tolerance = 1e-6 * float(cfg["physics"]["D"])
    checks = {}
    patch_vertices = {}
    patch_centres = {}
    for role in ("cylinder", "inlet", "outlet", "frontBack"):
        patch = patches.get(names[role])
        if not patch or patch["nFaces"] <= 0 or not 0 <= patch["startFace"] < face_count or \
                patch["startFace"] + patch["nFaces"] > face_count:
            raise CandidateDataError(f"missing or invalid mesh patch {role}")
        selection = faces[patch["startFace"]:patch["startFace"] + patch["nFaces"]]
        patch_vertices[role] = points[np.unique(selection)]
        patch_centres[role] = points[selection].mean(axis=1)
        expected_type = "empty" if role == "frontBack" else "wall" if role == "cylinder" else "patch"
        checks[f"{role}_type"] = patch["type"] == expected_type
    checks["patch_coverage"] = all(name in names.values() or patch["nFaces"] == 0 for name, patch in patches.items())
    centre = np.array(geometry["center"], dtype=float)
    for role, target_radius in (("cylinder", radius), ("inlet", outer_radius), ("outlet", outer_radius)):
        radii = np.linalg.norm(patch_vertices[role][:, :2] - centre, axis=1)
        checks[f"{role}_radius"] = bool(np.max(np.abs(radii - target_radius)) <= tolerance)
    checks["inlet_half"] = bool(np.all(patch_centres["inlet"][:, 0] < centre[0] + tolerance))
    checks["outlet_half"] = bool(np.all(patch_centres["outlet"][:, 0] > centre[0] - tolerance))
    lower, upper = float(points[:, 2].min()), float(points[:, 2].max())
    checks["span"] = abs(upper - lower - float(geometry["span"])) <= tolerance
    checks["centred_planes"] = abs(lower + float(geometry["span"]) / 2) <= tolerance and \
        abs(upper - float(geometry["span"]) / 2) <= tolerance
    checks["two_planes"] = bool(np.all(np.minimum(abs(points[:, 2] - lower), abs(points[:, 2] - upper)) <= tolerance))
    checks["empty_faces"] = patches[names["frontBack"]]["nFaces"] == 2 * cells
    circumferential = patches[names["cylinder"]]["nFaces"]
    wall = patch_vertices["cylinder"]
    wall = wall[wall[:, 2] < (lower + upper) / 2, :2] - centre
    angles = np.sort(np.arctan2(wall[:, 1], wall[:, 0]))
    spacing = np.diff(np.append(angles, angles[0] + 2 * np.pi)) if angles.size else np.array([])
    checks["uniform_wall_spacing"] = spacing.size == circumferential and \
        bool(np.max(abs(spacing - 2 * np.pi / circumferential)) <= 0.05 * 2 * np.pi / circumferential)
    radial = cells // circumferential
    checks["circumferential_resolution"] = circumferential == expected["n_theta"]
    checks["ogrid_topology"] = cells % circumferential == 0 and point_count == 2 * circumferential * (radial + 1)
    first_cell, growth = None, None
    if checks["ogrid_topology"]:
        radii = np.sort(np.linalg.norm(points[:, :2] - centre, axis=1)).reshape(radial + 1, 2 * circumferential)
        rings = radii.mean(axis=1)
        steps = np.diff(rings)
        checks["radial_layers"] = bool(np.max(np.ptp(radii, axis=1)) <= tolerance and np.all(steps > 0))
        first_cell = float(steps[0])
        checks["first_cell"] = abs(first_cell / expected["first_cell"] - 1) <= 0.05
        if steps.size >= 2 and np.all(steps > 0):
            ratios = steps[1:] / steps[:-1]
            growth = float(np.median(ratios))
            checks["radial_growth"] = bool(np.max(abs(ratios - expected["q"])) <= 0.05 * (expected["q"] - 1))
        else:
            checks["radial_growth"] = False
    return all(checks.values()), {"checks": checks, "span_m": upper - lower,
                                 "ogrid": {"n_theta": circumferential, "n_r": radial,
                                           "first_cell": first_cell, "q": growth, "n_cells": cells}}
