"""Site geometry for the fleet simulator: axis-aligned boxes, lidar raycasting and footprint collision tests.

The site is a list of boxes [x0, y0, x1, y1] (metres, map frame). Robots are discs. Everything is numpy-vectorised;
one 360-beam scan against the whole site takes about a millisecond.
"""
import json
import math
from pathlib import Path

import numpy as np

ROBOT_RADIUS = 0.105          # TurtleBot3 Burger footprint (Nav2 robot_radius for the Burger)
TURRET_RADIUS = 0.055         # LDS-01 housing: the only part of another Burger in the scan plane
LIDAR_OFFSET = (-0.032, 0.0)  # base_footprint -> base_scan in the Burger URDF (x, y)


def load_site(path):
    site = json.loads(Path(path).read_text())
    return site, [tuple(float(v) for v in b['box']) for b in site['boxes']]


class World:
    """Static boxes (site + unmapped extras) with segment arrays for raycasting."""

    def __init__(self, boxes):
        self.boxes = np.asarray(boxes, dtype=float).reshape(-1, 4)
        segs = []
        for x0, y0, x1, y1 in self.boxes:
            segs += [(x0, y0, x1, y0), (x1, y0, x1, y1), (x1, y1, x0, y1), (x0, y1, x0, y0)]
        s = np.asarray(segs, dtype=float)
        self.p = s[:, :2]
        self.e = s[:, 2:] - s[:, :2]
        self.lo = np.minimum(s[:, :2], s[:, 2:])
        self.hi = np.maximum(s[:, :2], s[:, 2:])

    def box_distance(self, x, y):
        """Distance from (x, y) to the nearest box (0 inside a box)."""
        b = self.boxes
        dx = np.maximum(np.maximum(b[:, 0] - x, 0.0), x - b[:, 2])
        dy = np.maximum(np.maximum(b[:, 1] - y, 0.0), y - b[:, 3])
        return float(np.sqrt(dx * dx + dy * dy).min())

    def disc_free(self, x, y, r=ROBOT_RADIUS):
        return self.box_distance(x, y) >= r

    def raycast(self, ox, oy, angles, max_range, circles=()):
        """Ranges from (ox, oy) along world angles; inf where nothing is hit within max_range.
        circles: [(cx, cy, radius)] dynamic obstacles (other robots' lidar housings)."""
        m = max_range + 0.05
        keep = ((self.hi[:, 0] >= ox - m) & (self.lo[:, 0] <= ox + m) &
                (self.hi[:, 1] >= oy - m) & (self.lo[:, 1] <= oy + m))
        dx, dy = np.cos(angles), np.sin(angles)
        best = np.full(angles.shape, np.inf)
        if keep.any():
            px, py = self.p[keep, 0] - ox, self.p[keep, 1] - oy
            ex, ey = self.e[keep, 0], self.e[keep, 1]
            den = dx[:, None] * ey[None, :] - dy[:, None] * ex[None, :]
            with np.errstate(divide='ignore', invalid='ignore'):
                r = (px[None, :] * ey[None, :] - py[None, :] * ex[None, :]) / den
                u = (px[None, :] * dy[:, None] - py[None, :] * dx[:, None]) / den
            ok = (np.abs(den) > 1e-12) & (r > 1e-6) & (u >= -1e-9) & (u <= 1 + 1e-9)
            r = np.where(ok, r, np.inf)
            best = r.min(axis=1)
        for cx, cy, rad in circles:
            fx, fy = ox - cx, oy - cy
            b = dx * fx + dy * fy
            c = fx * fx + fy * fy - rad * rad
            disc = b * b - c
            with np.errstate(invalid='ignore'):
                t = -b - np.sqrt(disc)
            t = np.where((disc >= 0) & (t > 1e-6), t, np.inf)
            best = np.minimum(best, t)
        best[best > max_range] = np.inf
        return best


def wrap(a):
    return (a + math.pi) % (2 * math.pi) - math.pi
