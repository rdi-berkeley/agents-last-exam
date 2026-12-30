"""Evaluator reference checker for the Stage 4 cell: two exact-mesh RefCheckers (refcheck.py), one per robot, placed by
the cell's base transforms, plus every pair of geometries belonging to DIFFERENT robots (arm against arm, the UR5e
tool and the Franka Hand included). q is the both_arms 13-vector: UR joints (Stage 1 order), then fr3_joint1..7.

  CellRefChecker(ref_dir, spec_ur, spec_fr, cell, obstacle_offset)
  .collisions(q, first_only) -> [('limit'|'obstacle'|'self'|'inter_arm', a, b)]
  .valid(q), .distances(q) -> {'obstacle', 'self', 'inter_arm'} minima (exact meshes)
  .edge_states(a, b, eps), .path_valid(P, eps)
"""
import math

import fcl
import numpy as np

from refcheck import RefChecker


class CellRefChecker:
    def __init__(self, ref_dir, spec_ur, spec_fr, cell, obstacle_offset=0.0):
        self.ur = RefChecker(ref_dir, spec_ur, cell, obstacle_offset)
        self.fr = RefChecker(ref_dir, spec_fr, cell, obstacle_offset)
        self.n_ur, self.n = self.ur.n, self.ur.n + self.fr.n
        self.lower = np.concatenate([self.ur.lower, self.fr.lower])
        self.upper = np.concatenate([self.ur.upper, self.fr.upper])
        self._sweep = np.concatenate([self.ur._sweep, self.fr._sweep])

    def split(self, q):
        q = np.asarray(q, float)
        return q[:self.n_ur], q[self.n_ur:]

    def in_bounds(self, q):
        q = np.asarray(q, float)
        return q.shape == (self.n,) and bool(np.all(np.isfinite(q)) and np.all(q >= self.lower - 1e-9) and np.all(q <= self.upper + 1e-9))

    def _inter(self, first_only):
        out = []
        req = fcl.CollisionRequest()
        for g1 in self.ur.geoms:
            for g2 in self.fr.geoms:
                if np.linalg.norm(g1['c'] - g2['c']) > g1['rbound'] + g2['rbound']:
                    continue
                if fcl.collide(g1['obj'], g2['obj'], req, fcl.CollisionResult()):
                    out.append(('inter_arm', 'ur:' + g1['name'], 'fr3:' + g2['name']))
                    if first_only:
                        return out
        return out

    def collisions(self, q, first_only=False):
        if not self.in_bounds(q):
            if first_only:
                return [('limit', '', '')]
        qa, qb = self.split(q)
        out = []
        if not self.in_bounds(q):
            out.append(('limit', '', ''))
        qa = np.clip(qa, self.ur.lower, self.ur.upper); qb = np.clip(qb, self.fr.lower, self.fr.upper)
        out += self.ur.collisions(qa, first_only=first_only)
        if first_only and out:
            return out
        out += self.fr.collisions(qb, first_only=first_only)
        if first_only and out:
            return out
        self.ur._pose(qa); self.fr._pose(qb)
        out += self._inter(first_only)
        return out

    def valid(self, q):
        return not self.collisions(q, first_only=True)

    def distances(self, q):
        qa, qb = self.split(q)
        da, db = self.ur.distances(qa), self.fr.distances(qb)
        self.ur._pose(qa); self.fr._pose(qb)
        dreq = fcl.DistanceRequest()
        best = math.inf
        for g1 in self.ur.geoms:
            for g2 in self.fr.geoms:
                lb = np.linalg.norm(g1['c'] - g2['c']) - g1['rbound'] - g2['rbound']
                if lb > min(best, 0.1):
                    continue
                best = min(best, fcl.distance(g1['obj'], g2['obj'], dreq, fcl.DistanceResult()))
        return {'obstacle': min(da['obstacle'], db['obstacle']), 'self': min(da['self_checked'], db['self_checked']),
                'self_all': min(da['self_all'], db['self_all']), 'inter_arm': best}

    def edge_states(self, a, b, eps):
        a, b = np.asarray(a, float), np.asarray(b, float)
        N = max(1, int(math.ceil(float(self._sweep @ np.abs(b - a)) / eps)))
        return [a + (b - a) * (k / N) for k in range(N + 1)]

    def path_valid(self, P, eps):
        P = [np.asarray(p, float) for p in P]
        for i, (a, b) in enumerate(zip(P[:-1], P[1:])):
            for q in self.edge_states(a, b, eps):
                c = self.collisions(q, first_only=True)
                if c:
                    return False, f'segment {i}: {c[0]} at q={np.round(q, 4).tolist()}'
        return True, f'{len(P) - 1} segments collision-free at {eps} m (exact meshes, both arms)'
