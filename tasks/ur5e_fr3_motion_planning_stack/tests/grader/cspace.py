"""Analytic joint-space test problems for the planner API (numpy + math only).

The evaluator hands a BallChecker to the submission's planner_api.plan(request, checker). Obstacles are closed balls
in joint space. Validity is exact: no subdivision, so every planner sees the same graph and the A* optimum of the
contracted lattice is unique.

  is_state_valid(q)       q inside the bounds (continuous joints: any value) and outside every ball
  is_edge_valid(a, b)     both endpoints valid and the straight segment a -> a + delta(a, b) misses every ball
  state_queries           += 1 per state check, += 1 + ceil(|delta| / 0.05) per edge check (a stand-in for the cost
                          of a subdivided edge check, so that budgets on state queries are meaningful)
Continuous joints wrap: delta_j is taken in (-pi, pi], and ball images shifted by +-2 pi are checked.
"""
import itertools
import math

import numpy as np

TWO_PI = 2.0 * math.pi
EDGE_QUERY_STEP = 0.05


class BallChecker:
    def __init__(self, lower, upper, continuous, balls):
        self.lower = np.asarray(lower, dtype=float)
        self.upper = np.asarray(upper, dtype=float)
        self.continuous = np.asarray(continuous, dtype=bool)
        self.n = len(self.lower)
        self.state_queries = 0
        self.edge_queries = 0
        cs = np.array([b['center'] for b in balls], dtype=float).reshape(-1, self.n)
        rs = np.array([b['radius'] for b in balls], dtype=float)
        # images of the ball centres for continuous joints
        shifts = [(-TWO_PI, 0.0, TWO_PI) if c else (0.0,) for c in self.continuous]
        imgs, rad = [], []
        for c, r in zip(cs, rs):
            for s in itertools.product(*shifts):
                imgs.append(c + np.array(s))
                rad.append(r)
        self.C = np.array(imgs).reshape(-1, self.n)
        self.R = np.array(rad)

    def delta(self, a, b):
        d = np.asarray(b, dtype=float) - np.asarray(a, dtype=float)
        if self.continuous.any():
            d = np.where(self.continuous, (d + math.pi) % TWO_PI - math.pi, d)
        return d

    def normalize(self, q):
        q = np.asarray(q, dtype=float).copy()
        if self.continuous.any():
            q[self.continuous] = (q[self.continuous] + math.pi) % TWO_PI - math.pi
        return q

    def _in_bounds(self, q):
        return bool(np.all((q >= self.lower - 1e-12) & (q <= self.upper + 1e-12) | self.continuous))

    def _free_point(self, q):
        if not len(self.R):
            return True
        return bool(np.all(np.linalg.norm(self.C - self.normalize(q)[None, :], axis=1) > self.R))

    def _free_segment(self, a, d):
        if not len(self.R):
            return True
        a = self.normalize(a)
        dd = float(d @ d)
        if dd == 0.0:
            return self._free_point(a)
        t = np.clip(((self.C - a[None, :]) @ d) / dd, 0.0, 1.0)
        p = a[None, :] + t[:, None] * d[None, :]
        return bool(np.all(np.linalg.norm(self.C - p, axis=1) > self.R))

    def is_state_valid(self, q):
        self.state_queries += 1
        q = np.asarray(q, dtype=float)
        return q.shape == (self.n,) and bool(np.all(np.isfinite(q))) and self._in_bounds(q) and self._free_point(q)

    def is_edge_valid(self, q_start, q_end):
        a, b = np.asarray(q_start, dtype=float), np.asarray(q_end, dtype=float)
        self.edge_queries += 1
        if a.shape != (self.n,) or b.shape != (self.n,):
            self.state_queries += 1
            return False
        d = self.delta(a, b)
        self.state_queries += 1 + int(math.ceil(float(np.linalg.norm(d)) / EDGE_QUERY_STEP))
        return (self._in_bounds(a) and self._in_bounds(b) and self._free_point(a) and self._free_point(b)
                and self._free_segment(a, d))

    # ---- evaluator-side helpers (no counters) ----
    def path_valid(self, P):
        P = [np.asarray(p, dtype=float) for p in P]
        for p in P:
            if p.shape != (self.n,) or not np.all(np.isfinite(p)) or not self._in_bounds(p) or not self._free_point(p):
                return False
        return all(self._free_segment(a, self.delta(a, b)) for a, b in zip(P[:-1], P[1:]))

    def path_cost(self, P):
        return float(sum(np.linalg.norm(self.delta(a, b)) for a, b in zip(P[:-1], P[1:])))


def from_spec(spec):
    return BallChecker(spec['lower'], spec['upper'], spec['continuous'], spec['balls'])


def lattice_report(P, start, goal, origin, h, continuous, tol=1e-7):
    """(ok, reason) for an A* path: interior waypoints on the lattice origin + k h, consecutive interior waypoints
    differing along ONE axis (collinear lattice steps may be merged), first/last interior waypoints corners of the
    start/goal cells, exact endpoints."""
    P = [np.asarray(p, dtype=float) for p in P]
    o, h, cont = np.asarray(origin, float), np.asarray(h, float), np.asarray(continuous, bool)

    def wrap(d):
        return np.where(cont, (d + math.pi) % TWO_PI - math.pi, d)

    if len(P) < 2:
        return False, 'fewer than 2 waypoints'
    if np.max(np.abs(wrap(P[0] - np.asarray(start)))) > 1e-9 or np.max(np.abs(wrap(P[-1] - np.asarray(goal)))) > 1e-9:
        return False, 'path does not start/end at the exact start/goal'
    inner = P[1:-1]
    if not inner:
        return False, 'no lattice node on the path (start connected directly to goal)'
    K = []
    for p in inner:
        k = wrap(p - o) / h
        if np.max(np.abs(k - np.round(k))) > tol:
            return False, f'waypoint {p.tolist()} is not a lattice node'
        K.append(np.round(k))

    mod = np.where(cont, np.round(TWO_PI / h), 0.0)

    def same_index(a, b):          # lattice indices equal (modulo the ring size for continuous joints)
        d = a - b
        d = np.where(cont, (d + mod / 2) % np.where(cont, mod, 1.0) - mod / 2, d)
        return np.abs(d) < 0.5

    def corner_of(q, k):
        x = wrap(np.asarray(q, float) - o) / h
        return bool(np.all(same_index(k, np.floor(x + 1e-12)) | same_index(k, np.ceil(x - 1e-12))))

    if not corner_of(start, K[0]):
        return False, 'first lattice node is not a corner of the start cell'
    if not corner_of(goal, K[-1]):
        return False, 'last lattice node is not a corner of the goal cell'
    for a, b in zip(K[:-1], K[1:]):
        diff = b - a
        if cont.any():
            m = np.round(TWO_PI / h)
            diff = np.where(cont, (diff + m / 2) % m - m / 2, diff)
        if int(np.sum(np.abs(diff) > 0.5)) != 1:
            return False, f'lattice step {a.tolist()} -> {b.tolist()} is not along one axis'
    return True, f'{len(inner)} lattice nodes, axis-aligned steps, cell-corner connectors'
