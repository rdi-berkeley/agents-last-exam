"""Map a file's world into the reference world, and carry the reference camera into a file's world.

The instruction fixes no world axes, units, origin or facing, so the comparison removes them
with one similarity transform per file (x_ref = s R x + t), found in two steps:

1. Axes and scale from the input OBJ, which is the reference at frame index 44: the file's
   undeformed character as its object transform places it at that time is fitted to the OBJ
   (vertex i to vertex i). When that fit is exact (RMS residual within REST_FIT_MAX of the
   height: the supplied pose rigged in place) it is used; otherwise (a mesh rebound in another
   pose, or the reference FBX, whose bind pose is not the OBJ) the deformed character at that
   time is fitted instead.
2. Facing and placement over the whole clip: a rotation about the vertical axis and a
   translation fitted to the 19 joint positions at all 409 frames. Where an animator puts the
   character's path and which way the whole performance faces are free choices (the camera
   follows them), as long as the motion relative to that placement is right.

Holding the input pose for the whole clip goes through the same two steps, which is the
no-motion baseline every part is normalised against.
"""

from __future__ import annotations

import math

import numpy as np

REST_FIT_MAX = 0.005


def umeyama(src: np.ndarray, dst: np.ndarray) -> tuple[float, np.ndarray, np.ndarray]:
    """s, R, t minimising |s R src + t - dst|^2 with det(R) = +1."""
    mu_s, mu_d = src.mean(0), dst.mean(0)
    a, b = src - mu_s, dst - mu_d
    u, d, vt = np.linalg.svd(b.T @ a / len(src))
    sign = np.eye(3)
    if np.linalg.det(u) * np.linalg.det(vt) < 0:
        sign[2, 2] = -1.0
    rot = u @ sign @ vt
    var = (a ** 2).sum() / len(src)
    scale = float(np.trace(np.diag(d) @ sign) / var) if var > 0 else float("nan")
    return scale, rot, mu_d - scale * rot @ mu_s


def apply(m: np.ndarray, points: np.ndarray) -> np.ndarray:
    return points @ m[:3, :3].T + m[:3, 3]


def matrix(scale: float, rot: np.ndarray, trans: np.ndarray) -> np.ndarray:
    m = np.eye(4)
    m[:3, :3] = scale * rot
    m[:3, 3] = trans
    return m


def anchor_fit(rest: np.ndarray, posed: np.ndarray, obj: np.ndarray) -> tuple[np.ndarray, dict]:
    height = float(obj[:, 2].max() - obj[:, 2].min())
    fits = {}
    for name, points in (("rest", rest), ("posed", posed)):
        if not np.isfinite(points).all():
            continue
        s, r, t = umeyama(points, obj)
        if math.isfinite(s) and s > 0:
            res = float(np.sqrt(((s * points @ r.T + t - obj) ** 2).sum(1).mean())) / height
            fits[name] = (matrix(s, r, t), s, res)
    if not fits:
        return None, {"anchor": None}
    kind = "rest" if "rest" in fits and fits["rest"][2] <= REST_FIT_MAX else "posed"
    if kind not in fits:
        return None, {"anchor": None}
    m, s, res = fits[kind]
    return m, {"anchor": kind, "scale": s, "rms_residual": res,
               "fits": {k: {"scale": v[1], "rms_residual": v[2]} for k, v in fits.items()}}


def facing_fit(cand: np.ndarray, ref: np.ndarray) -> np.ndarray:
    """Rotation about z and translation taking cand (frames, joints, 3) onto ref, least squares."""
    p, q = cand.reshape(-1, 3), ref.reshape(-1, 3)
    mp, mq = p.mean(0), q.mean(0)
    a, b = p - mp, q - mq
    theta = math.atan2(float((a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]).sum()),
                       float((a[:, 0] * b[:, 0] + a[:, 1] * b[:, 1]).sum()))
    c, s = math.cos(theta), math.sin(theta)
    rz = np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]])
    m = np.eye(4)
    m[:3, :3] = rz
    m[:3, 3] = mq - rz @ mp
    return m


def euler_xyz(angles) -> np.ndarray:
    x, y, z = angles
    cx, sx, cy, sy, cz, sz = math.cos(x), math.sin(x), math.cos(y), math.sin(y), math.cos(z), math.sin(z)
    rx = np.array([[1, 0, 0], [0, cx, -sx], [0, sx, cx]])
    ry = np.array([[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]])
    rz = np.array([[cz, -sz, 0], [sz, cz, 0], [0, 0, 1]])
    return rz @ ry @ rx


def reference_camera(spec: dict) -> np.ndarray:
    m = np.eye(4)
    m[:3, :3] = euler_xyz(spec["rotation_euler"])
    m[:3, 3] = spec["location"]
    return m


def camera_in_file(to_ref: np.ndarray, camera_ref: np.ndarray) -> tuple[np.ndarray, float]:
    """Camera-to-world matrix in the file's world (unit scale) and the file-to-reference scale."""
    scale = float(np.cbrt(np.linalg.det(to_ref[:3, :3])))
    rot = to_ref[:3, :3] / scale
    inv_rot = rot.T
    m = np.eye(4)
    m[:3, :3] = inv_rot @ camera_ref[:3, :3]
    m[:3, 3] = inv_rot @ (camera_ref[:3, 3] - to_ref[:3, 3]) / scale
    return m, scale
