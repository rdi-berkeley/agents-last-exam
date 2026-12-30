"""Count the Tower's floor slabs between the module tops and the Tower roof (numpy only).

The OBJ is in millimetres, +Z up, ground floor at z=0 (verify.py's gates hold before this runs).
Only the Tower rises above TOWER_MIN_MM (the Hall roof is at about 12.5 m and the modules reach
about 16.3 m; the Tower's roof is at 36-37 m), so the Tower's outline, its stair annex included,
is the 2-D convex hull of the face vertices above that height. A slab level is a height between
BAND_MM where nearly horizontal faces inside that outline, taken within WINDOW_MM of the height,
together cover at least COVER of the outline; heights less than MERGE_MM apart are one level (a
slab's top and underside). The reference renders show four slab levels in that band
(about 20, 24, 28 and 32 m) and the drawings four (21.1, 25.2, 29.3 and 33.4 m). A window of
0.3 m keeps a stair's treads, each a small strip, from adding up to a slab; curtain-wall transoms
along the outline's edge cover about 8% and do not count; partial floor plates beside a core or a
stair do.
"""

from __future__ import annotations

import numpy as np

TOWER_MIN_MM = 25_000.0
BAND_MM = (17_000.0, 34_000.0)
MIN_LEVELS = 2
COVER = 0.2
CELL_MM = 250.0
HORIZONTAL = 0.99
BIN_MM = 50.0
WINDOW_MM = 150.0
MERGE_MM = 1_000.0


def _hull(points: np.ndarray) -> np.ndarray:
    """Counter-clockwise convex hull (monotone chain) of 2-D points."""
    pts = np.unique(np.round(points, 3), axis=0)
    if len(pts) < 3:
        return pts

    def turn(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    chains = []
    for ordered in (pts, pts[::-1]):
        chain: list = []
        for p in ordered:
            while len(chain) >= 2 and turn(chain[-2], chain[-1], p) <= 0:
                chain.pop()
            chain.append(p)
        chains.append(chain[:-1])
    return np.array(chains[0] + chains[1])


def tower_levels(vertices: np.ndarray, faces: np.ndarray) -> dict:
    """The slab levels inside the Tower's outline; `passed` when there are at least MIN_LEVELS."""
    used = vertices[np.unique(faces)]
    hull = _hull(used[used[:, 2] >= TOWER_MIN_MM][:, :2])
    result = {"tower_outline_m2": 0.0, "slab_levels_mm": [], "slab_covers": [],
              "min_levels": MIN_LEVELS, "passed": False}
    if len(hull) < 3:
        return result
    lo, hi = hull.min(axis=0), hull.max(axis=0)
    xs = np.arange(lo[0] + CELL_MM / 2, hi[0], CELL_MM)
    ys = np.arange(lo[1] + CELL_MM / 2, hi[1], CELL_MM)
    gx, gy = np.meshgrid(xs, ys, indexing="ij")
    in_hull = np.ones(gx.shape, dtype=bool)
    for (ax, ay), (bx, by) in zip(hull, np.roll(hull, -1, axis=0)):
        in_hull &= (bx - ax) * (gy - ay) - (by - ay) * (gx - ax) >= -1e-9
    total = int(in_hull.sum())
    if not total:
        return result
    result["tower_outline_m2"] = round(total * CELL_MM * CELL_MM / 1e6, 1)

    tri = vertices[faces]
    normal = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    length = np.linalg.norm(normal, axis=1)
    z = tri[:, :, 2].mean(axis=1)
    keep = (length > 0) & (np.abs(normal[:, 2]) >= HORIZONTAL * length)
    keep &= (z >= BAND_MM[0] - WINDOW_MM) & (z <= BAND_MM[1] + WINDOW_MM)
    keep &= (tri[:, :, 0].max(axis=1) >= lo[0]) & (tri[:, :, 0].min(axis=1) <= hi[0])
    keep &= (tri[:, :, 1].max(axis=1) >= lo[1]) & (tri[:, :, 1].min(axis=1) <= hi[1])

    bins: dict[int, np.ndarray] = {}
    for t, height in zip(tri[keep], z[keep]):
        (ax, ay), (bx, by), (cx, cy) = t[0, :2], t[1, :2], t[2, :2]
        i0 = int(np.searchsorted(xs, min(ax, bx, cx)))
        i1 = int(np.searchsorted(xs, max(ax, bx, cx), side="right"))
        j0 = int(np.searchsorted(ys, min(ay, by, cy)))
        j1 = int(np.searchsorted(ys, max(ay, by, cy), side="right"))
        if i1 <= i0 or j1 <= j0:
            continue
        px, py = gx[i0:i1, j0:j1], gy[i0:i1, j0:j1]
        d1 = (bx - ax) * (py - ay) - (by - ay) * (px - ax)
        d2 = (cx - bx) * (py - by) - (cy - by) * (px - bx)
        d3 = (ax - cx) * (py - cy) - (ay - cy) * (px - cx)
        inside = ((d1 >= 0) & (d2 >= 0) & (d3 >= 0)) | ((d1 <= 0) & (d2 <= 0) & (d3 <= 0))
        inside &= in_hull[i0:i1, j0:j1]
        if inside.any():
            key = int(round(height / BIN_MM))
            if key not in bins:
                bins[key] = np.zeros(in_hull.shape, dtype=bool)
            bins[key][i0:i1, j0:j1] |= inside

    window = int(round(WINDOW_MM / BIN_MM))
    covers = {}
    for key in sorted(bins):
        if not BAND_MM[0] <= key * BIN_MM <= BAND_MM[1]:
            continue
        union = np.zeros(in_hull.shape, dtype=bool)
        for other in range(key - window, key + window + 1):
            if other in bins:
                union |= bins[other]
        covers[key] = float(union.sum()) / total
    groups: list[list[int]] = []
    for key in (key for key in sorted(covers) if covers[key] >= COVER):
        if groups and (key - groups[-1][-1]) * BIN_MM < MERGE_MM:
            groups[-1].append(key)
        else:
            groups.append([key])
    result["slab_levels_mm"] = [round(max(group) * BIN_MM) for group in groups]
    result["slab_covers"] = [round(max(covers[key] for key in group), 3) for group in groups]
    result["passed"] = len(groups) >= MIN_LEVELS
    return result
