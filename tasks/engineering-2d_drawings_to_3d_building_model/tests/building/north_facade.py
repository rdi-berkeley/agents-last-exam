"""Criterion 4: is the Hall's north facade a solid cladding envelope (numpy only)?

The OBJ is in millimetres, +Z up, ground floor at z=0 (verify.py's gates hold before this runs).
The Judge decided this criterion from line renders that also draw edges behind up to two surfaces:
it took a closed north wall with cladding ribs 1.3 m apart for a row of columns (Opus 5.5's run
5fd1c0b6, 3/3 NO in two verifications) and the reference solution's wall with denser ribs for
cladding. Whether the facade is closed is a question of geometry, answered here.

Looking south from the north, as elevation_north does, each cell of a CELL_MM grid over x and z
keeps the largest y of any face covering it: the first surface a ray from the north meets. The
Hall's columns are those outside the Tower's x range (its outline as in tower_levels.py: the
convex hull of what rises above TOWER_MIN_MM) where surfaces cover at least HALL_COVER_MM of
HALL_MM (the Hall is about 11.8 m high, its roof at 12.5 m in the drawings): a wall, a roof edge
or an open frame's columns and top beams. A beam or crane rail that only reaches into HALL_MM
covers a cell or two and does not make its columns Hall (MiniMax-M4's run 21f9fb70 drew the
outdoor crane runway east of the Tower up to 9.25 m). In those columns, within BAND_MM (below the Foodcourt's roof at 7.7-8 m), a cell is
open when a surface at least DEPTH_MM nearer the north stands above it in its column up to the
Hall's roof, or within SIDE_MM on both its left and its right: the view passes under a beam or
between frame members into the building. A step back or a slanted wall has a nearer surface on
one side only; a ray that meets nothing is infinitely deep. The facade is closed when at most
MAX_OPEN of those cells are open: the calibration's closed facades measure 0-4% (doors and
notches), north_facade_open's frame of columns and beams about 60%. Repeat the check above
the Foodcourt, whose wall can otherwise hide a missing Hall wall. In both bands explicit
glazing in the native model cannot stand in for opaque Hall panels. No shader or relief is required.
"""

from __future__ import annotations

import numpy as np

from tower_levels import TOWER_MIN_MM, _hull

CELL_MM = 250.0
BAND_MM = (500.0, 6_000.0)
UPPER_BAND_MM = (9_000.0, 10_500.0)
HALL_MM = (9_000.0, 13_000.0)
SIDE_MM = 3_000.0
DEPTH_MM = 3_000.0
MAX_OPEN = 0.25
HALL_COVER_MM = 1_000.0


def _north_depth(vertices: np.ndarray, faces: np.ndarray, top: float, skip=None):
    """x and z cell centres up to `top`, and per cell the largest y of a face covering it."""
    tri = vertices[faces]
    visible = tri[:, :, 2].min(axis=1) <= top
    tri = tri[visible]
    if not len(tri):
        return np.empty(0), np.empty(0), np.empty((0, 0))
    xs = np.arange(tri[:, :, 0].min() + CELL_MM / 2, tri[:, :, 0].max(), CELL_MM)
    zs = np.arange(CELL_MM / 2, top, CELL_MM)
    depth = np.full((len(xs), len(zs)), -np.inf)
    if skip is not None:
        tri = tri[~skip[visible]]
    for (ax, ay, az), (bx, by, bz), (cx, cy, cz) in tri:
        det = (bz - cz) * (ax - cx) + (cx - bx) * (az - cz)
        if abs(det) < 1.0:  # seen edge-on from the north
            continue
        i0 = int(np.searchsorted(xs, min(ax, bx, cx)))
        i1 = int(np.searchsorted(xs, max(ax, bx, cx), side="right"))
        j0 = int(np.searchsorted(zs, min(az, bz, cz)))
        j1 = int(np.searchsorted(zs, max(az, bz, cz), side="right"))
        if i1 <= i0 or j1 <= j0:
            continue
        px, pz = np.meshgrid(xs[i0:i1], zs[j0:j1], indexing="ij")
        u = ((bz - cz) * (px - cx) + (cx - bx) * (pz - cz)) / det
        v = ((cz - az) * (px - cx) + (ax - cx) * (pz - cz)) / det
        w = 1.0 - u - v
        inside = (u >= -1e-9) & (v >= -1e-9) & (w >= -1e-9)
        block = depth[i0:i1, j0:j1]
        np.maximum(block, np.where(inside, u * ay + v * by + w * cy, -np.inf), out=block)
    return xs, zs, depth


def _hall_columns(vertices, faces, xs, zs, depth):
    used = vertices[np.unique(faces)]
    hull = _hull(used[used[:, 2] >= TOWER_MIN_MM][:, :2])
    tower = np.zeros(len(xs), dtype=bool)
    if len(hull) >= 3:
        tower = (xs >= hull[:, 0].min() - CELL_MM) & (xs <= hull[:, 0].max() + CELL_MM)
    return (np.isfinite(depth[:, zs >= HALL_MM[0]]).sum(axis=1) * CELL_MM >= HALL_COVER_MM) & ~tower


def _open_share(depth, hall, band, opaque=None, hall_front=None):
    above = np.maximum.accumulate(depth[:, ::-1], axis=1)[:, ::-1]
    above = np.concatenate([above[:, 1:], np.full((len(depth), 1), -np.inf)], axis=1)[:, band]
    cells = depth[:, band]
    nearest = cells.max(axis=1)
    radius = int(round(SIDE_MM / CELL_MM))
    left = np.array([nearest[max(0, col - radius):col].max(initial=-np.inf) for col in range(len(depth))])
    right = np.array([nearest[col + 1:col + 1 + radius].max(initial=-np.inf) for col in range(len(depth))])
    cover = np.maximum(np.minimum(left, right)[:, None], above)
    missing = ~np.isfinite(cells) | (cells < cover - DEPTH_MM)
    if opaque is not None:
        required = np.maximum(cover, cells)
        if hall_front is not None:
            # A glazed Foodcourt can stand well in front of the Hall. Look
            # through it for opaque panels at the upper Hall wall's depth.
            foreground = np.isfinite(hall_front) & (cells > hall_front + DEPTH_MM)
            required = np.where(foreground, hall_front, required)
        panels = opaque[:, band]
        missing |= ~np.isfinite(panels) | (panels < required - DEPTH_MM)
    return float(missing[hall].mean())


def north_facade(vertices: np.ndarray, faces: np.ndarray, glazing=None) -> dict:
    result = {"hall_width_m": 0.0, "open_share": None, "upper_open_share": None,
              "max_open": MAX_OPEN, "passed": False}
    xs, zs, depth = _north_depth(vertices, faces, HALL_MM[1])
    hall = _hall_columns(vertices, faces, xs, zs, depth)
    if not hall.any():
        return result
    opaque = None
    if glazing is not None and glazing.any():
        _, _, opaque = _north_depth(vertices, faces, HALL_MM[1], skip=glazing)
    upper_band = (zs >= UPPER_BAND_MM[0]) & (zs <= UPPER_BAND_MM[1])
    hall_front = depth[:, upper_band].max(axis=1, keepdims=True)
    lower = _open_share(depth, hall, (zs >= BAND_MM[0]) & (zs <= BAND_MM[1]), opaque, hall_front)
    upper = _open_share(depth, hall, upper_band, opaque)
    result.update(hall_width_m=round(float(hall.sum()) * CELL_MM / 1000, 1),
                  open_share=round(lower, 3), upper_open_share=round(upper, 3),
                  passed=max(lower, upper) <= MAX_OPEN)
    return result
