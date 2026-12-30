"""Readers for OpenFOAM-12 function-object output and the solver log.

All readers merge restarts: postProcessing/<fo>/<startTime>/<file> directories are read in
start-time order and later segments replace overlapping times of earlier ones.
"""
from __future__ import annotations

import math
import re
from pathlib import Path

import numpy as np

from .config import derived
from .errors import CandidateDataError

_NUM = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?|nan|inf|-inf"


def _segments(case: Path, fo: str, fname: str) -> list[Path]:
    root = Path(case) / "postProcessing" / fo
    if not root.is_dir():
        raise CandidateDataError(f"no postProcessing/{fo} in {case}")
    segs = []
    for d in root.iterdir():
        try:
            t0 = float(d.name)
        except ValueError:
            continue
        f = d / fname
        if f.is_file():
            segs.append((t0, f))
    if not segs:
        raise CandidateDataError(f"no {fname} under postProcessing/{fo} in {case}")
    return [f for _, f in sorted(segs)]


def _merge(chunks: list[np.ndarray]) -> np.ndarray:
    out = None
    for c in chunks:
        if c.size == 0:
            continue
        if c.ndim != 2 or c.shape[1] < 2 or not np.all(np.isfinite(c)):
            raise CandidateDataError("invalid or non-finite time series")
        if out is None:
            out = c
        else:
            if out.shape[1] != c.shape[1]:
                raise CandidateDataError("inconsistent time-series columns across restarts")
            out = np.vstack([out[out[:, 0] < c[0, 0] - 1e-12], c])
    if out is None:
        raise CandidateDataError("empty time series")
    if np.any(np.diff(out[:, 0]) <= 0):
        raise CandidateDataError("time series is not strictly increasing")
    return out


def _numbers(line: str) -> list[float]:
    return [float(x) for x in re.findall(_NUM, line)]


def text_lines(path):
    try:
        return path.read_text().splitlines()
    except UnicodeDecodeError as exc:
        raise CandidateDataError(f"non-text raw output: {path}") from exc


def numeric_rows(rows):
    if not rows or not rows[0] or any(len(row) != len(rows[0]) for row in rows):
        raise CandidateDataError("empty or inconsistent raw-output rows")
    return np.array(rows, float)


def read_table(case, fo: str, fname: str) -> np.ndarray:
    chunks = []
    for f in _segments(case, fo, fname):
        rows = []
        for line in text_lines(f):
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            rows.append(_numbers(line))
        if rows:
            chunks.append(numeric_rows(rows))
    return _merge(chunks)


def read_forces(case) -> dict:
    """Forces [N] and moments [N m] from the `forces` function object.

    Columns: t, F_pressure(3), F_viscous(3), M_pressure(3), M_viscous(3).
    """
    a = read_table(case, "forces", "forces.dat")
    if a.shape[1] != 13:
        raise CandidateDataError(f"unexpected forces.dat layout ({a.shape[1]} numbers per row)")
    return {"t": a[:, 0], "Fp": a[:, 1:4], "Fv": a[:, 4:7], "Mp": a[:, 7:10], "Mv": a[:, 10:13]}


def read_probe_header(f: Path) -> list[tuple[float, float, float]]:
    pts = []
    for line in text_lines(f):
        line = line.lstrip()
        if not line.strip():
            continue
        if line.startswith("# Probe"):
            if "(" not in line or ")" not in line:
                raise CandidateDataError("malformed probe header")
            nums = _numbers(line.split(")", 1)[0].split("(", 1)[1])
            if len(nums) != 3 or not all(math.isfinite(value) for value in nums):
                raise CandidateDataError("invalid probe coordinates")
            pts.append(tuple(nums))
        elif not line.startswith("#"):
            break
    return pts


def read_probes(case, fo: str = "probes", field: str = "U") -> dict:
    segs = _segments(case, fo, field)
    pts = read_probe_header(segs[0])
    chunks = []
    for f in segs:
        rows = []
        for line in text_lines(f):
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            rows.append(_numbers(line))
        if rows:
            data = numeric_rows(rows)
            locations = read_probe_header(f)
            order = probe_order(locations, pts)
            width = 3 if field == "U" else 1
            if data.shape[1] != 1 + len(locations) * width:
                raise CandidateDataError("probe header does not match data columns")
            columns = data[:, 1:].reshape(len(data), len(locations), width)[:, order, :]
            chunks.append(np.column_stack((data[:, 0], columns.reshape(len(data), -1))))
    a = _merge(chunks)
    t = a[:, 0]
    vals = a[:, 1:]
    npt = len(pts)
    expected_columns = npt * (3 if field == "U" else 1)
    if not npt or vals.shape[1] != expected_columns:
        raise CandidateDataError("probe header does not match data columns")
    if field == "U":
        vals = vals.reshape(len(t), npt, 3)
    return {"t": t, "points": pts, "values": vals}


def probe_order(actual, expected, tolerance=1e-6):
    actual = np.asarray(actual, dtype=float)
    expected = np.asarray(expected, dtype=float)
    if actual.shape != expected.shape or actual.ndim != 2 or actual.shape[1] != 3 or not len(actual):
        raise CandidateDataError("probe locations differ from the required physical locations")
    distances = np.max(np.abs(expected[:, None, :] - actual[None, :, :]), axis=2)
    matches = distances <= tolerance
    if not np.all(matches.sum(axis=0) == 1) or not np.all(matches.sum(axis=1) == 1):
        raise CandidateDataError("missing, duplicate or incorrect physical probe location")
    return np.argmax(matches, axis=1)


def read_flow(case) -> dict:
    fin = read_table(case, "flowIn", "surfaceFieldValue.dat")
    fout = read_table(case, "flowOut", "surfaceFieldValue.dat")
    if fin.shape[1] != 2 or fout.shape[1] != 2:
        raise CandidateDataError("invalid flow-rate columns")
    n = min(len(fin), len(fout))
    return {"t": fin[:n, 0], "Q_in": fin[:n, 1], "Q_out": fout[:n, 1]}


def read_log(log: Path) -> dict:
    """Courant numbers, continuity errors and timing from an icoFoam log."""
    co, cont_local, cont_cum, exec_t, times = [], [], [], [], []
    warnings = 0
    for line in Path(log).read_text(errors="replace").splitlines():
        if line.startswith("Courant Number"):
            nums = _numbers(line)
            if not nums:
                raise CandidateDataError("malformed Courant log record")
            co.append(nums[-1])
        elif line.startswith("time step continuity errors"):
            nums = _numbers(line)
            if len(nums) < 3:
                raise CandidateDataError("malformed continuity log record")
            cont_local.append(nums[0])
            cont_cum.append(nums[2])
        elif line.startswith("ExecutionTime"):
            nums = _numbers(line)
            if not nums:
                raise CandidateDataError("malformed execution-time log record")
            exec_t.append(nums[0])
        elif line.startswith("Time = "):
            nums = _numbers(line)
            if not nums:
                raise CandidateDataError("malformed time log record")
            times.append(nums[0])
        elif "FOAM Warning" in line:
            warnings += 1
    return {"courant_max": max(co) if co else math.nan,
            "courant_max_after_10_steps": max(co[10:]) if len(co) > 10 else math.nan,
            "continuity_local_max": max(cont_local) if cont_local else math.nan,
            "continuity_cumulative_final": cont_cum[-1] if cont_cum else math.nan,
            "n_steps": len(times),
            "execution_time_s": exec_t[-1] if exec_t else math.nan,
            "warnings": warnings}


def coefficients(case, cfg: dict) -> dict:
    """C_D, C_L, C_M (about the cylinder axis) and their pressure/viscous parts.

    C = F / (0.5 rho U_ref^2 D b); C_M = M_z / (0.5 rho U_ref^2 D^2 b).
    """
    f = read_forces(case)
    d = derived(cfg)
    qA = d["q_ref"] * d["A_ref"]
    D = float(cfg["physics"]["D"])
    Fp, Fv = f["Fp"], f["Fv"]
    F = Fp + Fv
    M = f["Mp"] + f["Mv"]
    return {"t": f["t"], "t_star": f["t"] / d["t_ref"],
            "Cd": F[:, 0] / qA, "Cl": F[:, 1] / qA,
            "Cd_p": Fp[:, 0] / qA, "Cd_v": Fv[:, 0] / qA,
            "Cl_p": Fp[:, 1] / qA, "Cl_v": Fv[:, 1] / qA,
            "Cm": M[:, 2] / (qA * D), "Fx": F[:, 0], "Fy": F[:, 1], "Mz": M[:, 2]}


def surface_pressure_pa(case, cfg: dict) -> dict:
    """Surface-tap pressure in Pa (kinematic pressure times rho)."""
    pr = read_probes(case, "surfacePressure", "p")
    if pr["values"].shape[1] != len(cfg["outputs"]["surface_pressure_angles_deg"]):
        raise CandidateDataError("surface tap count differs from the public protocol")
    rho = float(cfg["physics"]["rho"])
    angles = list(cfg["outputs"]["surface_pressure_angles_deg"])
    radius = .501 * float(cfg["physics"]["D"])
    center = cfg["geometry"]["center"]
    points = [(center[0] + radius * math.cos(math.radians(angle)),
               center[1] + radius * math.sin(math.radians(angle)), 0.0) for angle in angles]
    order = probe_order(pr["points"], points)
    return {"t": pr["t"], "angles_deg": list(cfg["outputs"]["surface_pressure_angles_deg"]),
            "p_pa": pr["values"][:, order] * rho}
