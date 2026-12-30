"""Skeleton comparison against the reference animation, free of bone-axis conventions.

Only joint positions are used: the head of each of the 19 required bones (shoulder, elbow, wrist,
hip, knee, ankle, ...), in the reference world after the alignment (see replay.py). Bone axes,
rolls and tail placement, which differ between rig conventions, never enter.

- Pose (half of the skeleton part): at each of the 409 reference frames, joint positions and
  limb directions against the reference's. A joint scores 1 within DEAD_POS of its reference
  position and 0 beyond FULL_POS (fractions of the character height), linear between; a limb
  scores 1 within DEAD_ANGLE of the reference direction and 0 beyond FULL_ANGLE. The dead zones
  absorb where an animator places a joint inside the body.
- Activity (the other half), v1.1's joint ranges made convention-free and time-local: 12 joint
  angles between adjacent limbs plus the body's facing, each angle's range (max - min) in each of
  WINDOWS consecutive time windows, scored by the symmetric ratio min(o, t) / max(o, t) with both
  ranges floored at STILL_RANGE, so a joint the reference keeps still scores 1 when it is kept
  still and less the more it moves.
- The neck-to-head segment is left out of the directions and angles (its joints still count as
  positions): in the reference rig it is 3.5 cm long, so where an animator puts the head joint
  inside the skull decides its direction, which is rig convention, not motion.
- Both halves are normalised between holding the input pose (the reference at frame index 44)
  for the whole clip, which scores 0, and the reference itself, which scores 1.
"""

from __future__ import annotations

import numpy as np

REQUIRED = [
    "pelvis", "spine", "chest", "neck", "head",
    "clavicle.L", "upper_arm.L", "lower_arm.L", "hand.L",
    "clavicle.R", "upper_arm.R", "lower_arm.R", "hand.R",
    "thigh.L", "shin.L", "foot.L", "thigh.R", "shin.R", "foot.R",
]
J = {name: i for i, name in enumerate(REQUIRED)}

DEAD_POS, FULL_POS = 0.02, 0.15          # fractions of the character height
DEAD_ANGLE, FULL_ANGLE = 10.0, 60.0      # degrees
STILL_RANGE = 5.0                         # degrees
WINDOWS = 8


def _mid_hip(p):
    return (p[:, J["thigh.L"]] + p[:, J["thigh.R"]]) / 2


# Limb vectors: (from, to); "midhip" is the midpoint of the two hip joints.
LIMBS = {
    "trunk": ("midhip", "neck"),
    "hips": ("thigh.R", "thigh.L"),
    "shoulders": ("upper_arm.R", "upper_arm.L"),
    "clavicle.L": ("clavicle.L", "upper_arm.L"),
    "clavicle.R": ("clavicle.R", "upper_arm.R"),
    "upper_arm.L": ("upper_arm.L", "lower_arm.L"),
    "upper_arm.R": ("upper_arm.R", "lower_arm.R"),
    "forearm.L": ("lower_arm.L", "hand.L"),
    "forearm.R": ("lower_arm.R", "hand.R"),
    "thigh.L": ("thigh.L", "shin.L"),
    "thigh.R": ("thigh.R", "shin.R"),
    "shin.L": ("shin.L", "foot.L"),
    "shin.R": ("shin.R", "foot.R"),
}
# Joint angles between adjacent limbs (the second reversed where it points back along the chain).
ANGLES = {
    "torso_twist": ("hips", "shoulders", 1),
    "shoulder_girdle.L": ("trunk", "clavicle.L", 1),
    "shoulder_girdle.R": ("trunk", "clavicle.R", 1),
    "shoulder.L": ("clavicle.L", "upper_arm.L", 1),
    "shoulder.R": ("clavicle.R", "upper_arm.R", 1),
    "elbow.L": ("upper_arm.L", "forearm.L", 1),
    "elbow.R": ("upper_arm.R", "forearm.R", 1),
    "hip.L": ("trunk", "thigh.L", -1),
    "hip.R": ("trunk", "thigh.R", -1),
    "knee.L": ("thigh.L", "shin.L", 1),
    "knee.R": ("thigh.R", "shin.R", 1),
    "trunk_lean": ("trunk", "up", 1),
}


def _point(p, name):
    return _mid_hip(p) if name == "midhip" else p[:, J[name]]


def limbs(p: np.ndarray) -> dict[str, np.ndarray]:
    out = {}
    for name, (a, b) in LIMBS.items():
        v = _point(p, b) - _point(p, a)
        out[name] = v / np.maximum(np.linalg.norm(v, axis=1, keepdims=True), 1e-9)
    out["up"] = np.tile(np.array([0.0, 0.0, 1.0]), (len(p), 1))
    return out


def _angle(u, v):
    return np.degrees(np.arccos(np.clip((u * v).sum(1), -1.0, 1.0)))


def angle_series(p: np.ndarray) -> dict[str, np.ndarray]:
    lv = limbs(p)
    series = {name: _angle(lv[a], sign * lv[b]) for name, (a, b, sign) in ANGLES.items()}
    hips = lv["hips"]
    series["facing"] = np.degrees(np.unwrap(np.arctan2(hips[:, 1], hips[:, 0])))
    return series


def _ramp(err, dead, full):
    return np.clip(1.0 - (err - dead) / (full - dead), 0.0, 1.0)


def pose_similarity(cand: np.ndarray, ref: np.ndarray, height: float) -> dict:
    pos_err = np.linalg.norm(cand - ref, axis=2) / height                 # (frames, joints)
    pos = _ramp(pos_err, DEAD_POS, FULL_POS)
    lc, lr = limbs(cand), limbs(ref)
    ang = np.stack([_angle(lc[n], lr[n]) for n in LIMBS], 1)              # (frames, limbs)
    dirs = _ramp(ang, DEAD_ANGLE, FULL_ANGLE)
    per_frame = 0.5 * pos.mean(1) + 0.5 * dirs.mean(1)
    return {"similarity": float(per_frame.mean()), "position": float(pos.mean()),
            "joint_errors": {n: round(float(e), 4) for n, e in zip(REQUIRED, pos_err.mean(0))},
            "limb_errors": {n: round(float(e), 1) for n, e in zip(LIMBS, ang.mean(0))},
            "direction": float(dirs.mean()), "mean_joint_error": float(pos_err.mean()),
            "mean_limb_angle_error": float(ang.mean())}


def windowed_ranges(p: np.ndarray) -> dict[str, np.ndarray]:
    edges = np.linspace(0, len(p), WINDOWS + 1).round().astype(int)
    return {name: np.array([s[a:b].max() - s[a:b].min() for a, b in zip(edges[:-1], edges[1:])])
            for name, s in angle_series(p).items()}


def activity_similarity(cand: np.ndarray, ref: np.ndarray) -> dict:
    rc, rr = windowed_ranges(cand), windowed_ranges(ref)
    scores = {}
    for name in rr:
        o = np.maximum(rc[name], STILL_RANGE)
        t = np.maximum(rr[name], STILL_RANGE)
        scores[name] = np.minimum(o, t) / np.maximum(o, t)
    return {"similarity": float(np.mean([s.mean() for s in scores.values()])),
            "per_angle": {k: round(float(v.mean()), 4) for k, v in scores.items()}}


def score(cand: np.ndarray, ref: np.ndarray, static: np.ndarray, height: float) -> dict:
    """cand, ref and static (the input pose held, placed like cand) are (409, 19, 3) in the reference world."""
    pose = pose_similarity(cand, ref, height)
    pose_static = pose_similarity(static, ref, height)
    act = activity_similarity(cand, ref)
    act_static = activity_similarity(static, ref)

    def norm(v, b):
        return float(min(1.0, max(0.0, (v - b) / (1.0 - b)))) if b < 1 else 0.0

    pose_score = norm(pose["similarity"], pose_static["similarity"])
    activity_score = norm(act["similarity"], act_static["similarity"])
    return {"skeleton_score": 0.5 * pose_score + 0.5 * activity_score,
            "pose_score": pose_score, "activity_score": activity_score,
            "pose": pose, "pose_baseline": pose_static["similarity"],
            "activity": act, "activity_baseline": act_static["similarity"]}
