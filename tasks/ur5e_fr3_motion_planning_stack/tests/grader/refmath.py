"""Reference trajectories, metric definitions and rotation helpers used by the evaluator (numpy only)."""
import math

import numpy as np


class QuinticPath:
    """Rest-to-rest quintic segments through waypoints W[0..m] with durations T[0..m-1], then a hold of hold_after s.
    s(tau) = 10 tau^3 - 15 tau^4 + 6 tau^5: zero velocity and acceleration at every waypoint."""

    def __init__(self, W, T, hold_after=0.0):
        self.W = np.asarray(W, dtype=float)
        self.T = np.asarray(T, dtype=float)
        self.t0 = np.concatenate([[0.0], np.cumsum(self.T)])
        self.duration = float(self.t0[-1] + hold_after)
        self.n = self.W.shape[1]

    def sample(self, t):
        if t >= self.t0[-1]:
            z = np.zeros(self.n)
            return self.W[-1].copy(), z, z.copy()
        i = int(np.searchsorted(self.t0, t, side='right') - 1)
        i = min(max(i, 0), len(self.T) - 1)
        T = self.T[i]
        tau = (t - self.t0[i]) / T
        s = 10 * tau ** 3 - 15 * tau ** 4 + 6 * tau ** 5
        ds = (30 * tau ** 2 - 60 * tau ** 3 + 30 * tau ** 4) / T
        dds = (60 * tau - 180 * tau ** 2 + 120 * tau ** 3) / T ** 2
        dq = self.W[i + 1] - self.W[i]
        return self.W[i] + s * dq, ds * dq, dds * dq


class HoldRef:
    def __init__(self, target, duration):
        self.q = np.asarray(target, dtype=float)
        self.duration = float(duration)
        self.n = len(self.q)

    def sample(self, t):
        z = np.zeros(self.n)
        return self.q.copy(), z, z.copy()


def run_metrics(ts, torque_limit, settle_band):
    """Metrics exactly as defined in run_metrics.schema.json, from a timeseries dict of arrays."""
    e = np.asarray(ts['q_ref'], float) - np.asarray(ts['q'], float)
    K = e.shape[0]
    tl = np.asarray(torque_limit, float)
    per = {
        'rms_error_rad': np.sqrt(np.mean(e ** 2, axis=0)),
        'max_abs_error_rad': np.max(np.abs(e), axis=0),
        'final_error_rad': np.abs(e[-1]),
        'max_abs_velocity_rad_s': np.max(np.abs(np.asarray(ts['dq'], float)), axis=0),
        'max_abs_tau_requested_nm': np.max(np.abs(np.asarray(ts['tau_requested'], float)), axis=0),
        'max_abs_tau_applied_nm': np.max(np.abs(np.asarray(ts['tau_applied'], float)), axis=0),
    }
    agg = {k: float(np.max(v)) for k, v in per.items()}
    sat = np.any(np.abs(np.asarray(ts['tau_requested'], float)) > tl[None, :], axis=1)
    agg['saturation_fraction'] = float(np.mean(sat))
    agg['contact_ticks'] = int(np.sum(np.asarray(ts['ncon']).reshape(K) > 0))
    inside = np.max(np.abs(e), axis=1) <= settle_band
    if not inside[-1]:
        agg['settling_time_s'] = None
    else:
        outside = np.nonzero(~inside)[0]
        k0 = 0 if len(outside) == 0 else int(outside[-1]) + 1
        agg['settling_time_s'] = float(np.asarray(ts['t'], float)[k0])
    return {k: v.tolist() for k, v in per.items()}, agg


def close(a, b, rel=1e-6, abs_=1e-9):
    if a is None or b is None:
        return a is None and b is None
    a, b = np.asarray(a, float), np.asarray(b, float)
    return a.shape == b.shape and bool(np.all(np.abs(a - b) <= abs_ + rel * np.maximum(np.abs(a), np.abs(b))))


def rot_angle(Ra, Rb):
    M = np.asarray(Ra).T @ np.asarray(Rb)
    s = np.linalg.norm([M[2, 1] - M[1, 2], M[0, 2] - M[2, 0], M[1, 0] - M[0, 1]]) / 2.0
    c = (np.trace(M) - 1.0) / 2.0
    return float(math.atan2(s, max(-1.0, min(1.0, c))))


def quat_wxyz_to_mat(q):
    w, x, y, z = np.asarray(q, float) / np.linalg.norm(q)
    return np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                     [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                     [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])


def pose_T(p):
    T = np.eye(4)
    T[:3, :3] = quat_wxyz_to_mat(p.get('quat_wxyz', [1, 0, 0, 0]))
    T[:3, 3] = p['position']
    return T
