"""Score a delivered final.blend and preview.mp4 against the hidden reference animation.

Reward = 0.35 video + 0.20 replay + 0.30 skeleton + 0.15 Judge (v1.1's four parts and weights),
or 0 when a gate fails.

Replay. Blender 5.0.1 opens final.blend with --factory-startup --disable-autoexec (no startup
scripts, preferences, add-ons, Python drivers or scripts stored in the file) as the unprivileged
account nobody, in a scratch directory holding only a copy of the file, the input OBJ's vertex
positions and, for renders, camera placements; it writes raw joint positions, vertex positions
and renders (replay.py), which this process scores. The reference animation (Singing.fbx) goes
through the same replay.py to define the full-credit target. align.py maps each file's world
into the reference world.

Gates (reward 0): either file missing; the preview does not decode or shows no character
(v1.1: mean foreground under 0.5% of the frame); final.blend does not load, has no mesh with the
input's indexed surface deformed by an armature, lacks one of the 19 exact bone names
or has no action; the time base spans less than one frame; the character carries no
deforming vertex-group weight, or no vertex moves more than MIN_MOTION of the character's height
over the clip; no distributed articulated change attributable to skinning; the scene has no
camera; the preview copies a known reference stream or fails the consistency check: its
character masks, after one scale and shift for the whole clip, agree with the verifier's renders
of final.blend through its own scene camera at the 46 sample times with mean silhouette IoU
under PREVIEW_MATCH_MIN (the verifier's renders made solid like the preview's masks, frames.py).
Consistency is not proof of origin. Measure motion from the scene, not the delivered pixels.

Parts, each normalised so that holding the input pose scores 0 and the reference scores 1:
- video (35%): the saved-camera replay against the fitted-camera reference renders at the 46
  sample times (k/45), after one scale and shift for the whole clip (frames.py);
- replay (20%): the verifier's renders of final.blend through the reference camera, carried into
  final.blend's world by the alignment, against the same renders of the reference animation at
  the 46 sample times; the file's scene camera is not used (v1.1 reused it). The reference camera
  (reference_camera.json, 500 x 500 pixels, the clean video's left 500 columns) was fitted to the
  clean video's silhouettes of Singing.fbx; its renders of the reference agree with the video's
  masks at mean silhouette IoU 0.97 (frames.py's measure);
- skeleton (30%): joint positions and limb directions at all 409 frames, and joint activity per
  time window (skeleton.py);
- Judge (15%): v1.1's three YES/NO questions (review.py).
An image part is the mean over the frames of each frame's IoU normalised between a floor and 1;
the floor is the IoU that holding the input pose reaches on that frame, or SAME_POSE_MIN when
higher: two silhouettes of this character that overlap less than half (the reference against
itself time-reversed mostly overlaps 0.4 to 0.6) show different poses, and earn nothing.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import numpy as np

from . import align as A
from . import frames as F
from . import mesh
from . import review
from . import skeleton as S

HERE = Path(__file__).resolve().parent
BLENDER = "/opt/blender-5.0.1-linux-x64/blender"
NOBODY = 65534
REPLAY_TIMEOUT = 2400
N_REF, N_SAMPLES, ANCHOR_INDEX = 409, 46, 44
POSITIONS = [k / (N_SAMPLES - 1) for k in range(N_SAMPLES)]
P_ANCHOR = ANCHOR_INDEX / (N_REF - 1)
SHEET = list(range(0, N_SAMPLES, 5))          # 10 frames, positions i / 9
POSES = list(range(0, N_SAMPLES, 9))          # 6 pose states, positions 0, 0.2, ..., 1
WEIGHTS = {"video": 0.35, "replay": 0.20, "skeleton": 0.30, "judge": 0.15}

MIN_MOTION = 0.02            # of the character height
PREVIEW_MATCH_MIN = 0.93     # mean silhouette IoU, preview against final.blend's scene camera
MIN_FOREGROUND = 0.005       # v1.1
SAME_POSE_MIN = 0.5          # frame IoU below which a frame earns nothing


def cpu_count() -> int:
    try:
        quota, period = Path("/sys/fs/cgroup/cpu.max").read_text().split()
        if quota != "max":
            return max(1, int(int(quota) / int(period)))
    except (OSError, ValueError):
        pass
    return len(os.sched_getaffinity(0))


def read_obj_vertices(path: Path) -> np.ndarray:
    """The input OBJ's vertices as Blender's default OBJ import places them (forward -Z, up Y)."""
    rows = [line.split()[1:4] for line in path.read_text().splitlines() if line.startswith("v ")]
    v = np.array(rows, dtype=np.float64)
    return np.stack([v[:, 0], -v[:, 2], v[:, 1]], axis=1)


class Replayer:
    """Runs replay.py; a delivered file runs as nobody in a directory of its own."""

    def __init__(self, root: Path, assets: Path, blend: Path, anchor: np.ndarray):
        self.root, self.assets = root, assets
        self.blend = root / "in" / "final.blend"
        self.blend.parent.mkdir()
        shutil.copyfile(blend, self.blend)
        np.save(root / "anchor.npy", anchor)
        self.count = 0

    def run(self, mode: str, *, trusted: bool, cameras: dict | None = None) -> tuple[dict, Path]:
        self.count += 1
        work = self.root / f"{'reference' if trusted else 'candidate'}-{mode}-{self.count}"
        home, out = work / "home", work / "out"
        for d in (work, home, out):
            d.mkdir()
        for name in ("replay.py",):
            shutil.copy(HERE / name, work / name)
        shutil.copy(self.root / "anchor.npy", work / "anchor.npy")
        threads = str(cpu_count())
        command = [BLENDER, "-b", "--factory-startup", "--disable-autoexec"]
        if not trusted:
            shutil.copyfile(self.blend, work / "final.blend")
            command.append(str(work / "final.blend"))
        command += ["-noaudio", "-t", threads,
                    "--python", str(work / "replay.py"), "--", "--mode", mode, "--out", str(out),
                    "--anchor", str(work / "anchor.npy")]
        if trusted:
            command += ["--fbx", str(self.assets / "Singing.fbx")]
        if cameras is not None:
            (work / "cameras.json").write_text(json.dumps(cameras))
            command += ["--cameras", str(work / "cameras.json")]
        if not trusted and os.geteuid() == 0:
            for item in [work, *work.rglob("*")]:
                os.chown(item, NOBODY, NOBODY, follow_symlinks=False)
            command = ["setpriv", f"--reuid={NOBODY}", f"--regid={NOBODY}", "--clear-groups", "--", *command]
        env = {"PATH": "/usr/bin:/bin", "HOME": str(home), "TMPDIR": str(home), "LANG": "C.UTF-8",
               "LP_NUM_THREADS": threads}
        log = work / "blender.log"
        with open(log, "wb") as handle:
            completed = subprocess.run(command, cwd=work, env=env, stdout=handle, stderr=subprocess.STDOUT,
                                       stdin=subprocess.DEVNULL, timeout=REPLAY_TIMEOUT)
        tail = log.read_text(errors="replace")[-2000:]
        report_file = out / "report.json"
        if not report_file.is_file():
            if not trusted and not (out / "started").is_file():
                # Blender ended before the replay script ran: the file does not load.
                return {"status": "gate", "gate": "blend_unreadable", "log": tail[-500:]}, out
            raise RuntimeError(f"replay ({mode}) wrote no report (exit {completed.returncode}): {tail}")
        report = json.loads(report_file.read_text())
        if report.get("status") == "error":
            raise RuntimeError(f"replay ({mode}) failed: {report.get('traceback')}")
        return report, out


def load_dump(out: Path, n_vertices: int) -> dict:
    with np.load(out / "dump.npz", allow_pickle=False) as data:
        dump = {k: np.array(data[k], dtype=np.float64) for k in data.files}
    shapes = {"joints": (N_REF, 19, 3), "sample_vertices": (N_SAMPLES, n_vertices, 3),
              "anchor_posed": (n_vertices, 3), "anchor_rest": (n_vertices, 3),
              "unbound_vertices": (N_SAMPLES, n_vertices, 3), "skin_vertices": (N_SAMPLES, n_vertices, 3)}
    for key, shape in shapes.items():
        if dump[key].shape != shape:
            raise RuntimeError(f"replay dump {key} has shape {dump[key].shape}, expected {shape}")
    return dump


def camera_set(to_ref: np.ndarray, spec: dict, items: list[tuple[str, float]],
               moved: dict[str, np.ndarray] | None = None) -> dict:
    """The reference camera in a file's world for each (name, position); `moved` overrides to_ref."""
    renders = []
    scale = None
    for name, position in items:
        m, scale = A.camera_in_file((moved or {}).get(name, to_ref), A.reference_camera(spec))
        renders.append({"name": name, "position": position, "matrix": m.tolist()})
    return {"lens": spec["lens"], "sensor_width": spec["sensor_width"], "shift_x": spec["shift_x"],
            "shift_y": spec["shift_y"], "clip_start": spec["clip_start"] / scale, "clip_end": spec["clip_end"] / scale,
            "resolution": spec["resolution"], "renders": renders}


def masks_of(out: Path, names: list[str]) -> tuple[list[np.ndarray], list[np.ndarray]]:
    images = [F.load_rgba(out / f"{n}.png") for n in names]
    return images, [F.character_mask(i) for i in images]


def image_part(cand_ious: list[float], base_ious: list[float]) -> float:
    return float(np.mean([F.normalised(c, max(b, SAME_POSE_MIN)) for c, b in zip(cand_ious, base_ious)]))


def evaluate(blend: Path | None, preview: Path | None, assets: Path, work: Path, judge) -> dict:
    result: dict = {"reward": 0.0}
    missing = [n for n, p in (("final.blend", blend), ("preview.mp4", preview)) if p is None]
    if missing:
        result["failure"] = f"missing deliverable: {', '.join(missing)}"
        return result

    clean_digest = F.stream_digest(assets / "reference_clean.mp4")
    try:
        if F.stream_digest(preview) in (F.INPUT_STREAM_SHA256, clean_digest):
            result["failure"] = "preview.mp4 copies a reference video stream"
            return result
        preview_frames = F.read_frames(preview, POSITIONS)
    except F.VideoError as error:
        result["failure"] = f"preview.mp4 does not decode: {error}"
        return result
    preview_masks = [F.character_mask(f) for f in preview_frames]
    result["preview_foreground"] = float(np.mean([m.mean() for m in preview_masks]))
    if result["preview_foreground"] < MIN_FOREGROUND:
        result["failure"] = "preview shows no character"
        return result

    os.chmod(work, 0o755)
    obj = read_obj_vertices(assets / "Singing.obj")
    height = float(obj[:, 2].max() - obj[:, 2].min())
    spec = json.loads((HERE / "reference_camera.json").read_text())
    replayer = Replayer(work, assets, blend, obj)

    gt, gt_out = replayer.run("dump", trusted=True)
    if gt.get("status") != "ok":
        raise RuntimeError(f"reference replay did not complete: {gt}")
    cand, cand_out = replayer.run("dump", trusted=False)
    result["replay"] = {k: cand.get(k) for k in ("status", "gate", "character", "armature", "bone_mapping",
                                                 "missing_bones", "time_base", "weights", "scene", "scene_camera")}
    if cand.get("status") != "ok":
        result["failure"] = f"final.blend gate: {cand.get('gate')}"
        return result
    gt_dump, dump = load_dump(gt_out, len(obj)), load_dump(cand_out, len(obj))
    if not all(np.isfinite(values).all() for values in dump.values()):
        result["failure"] = "final.blend's animation gives non-finite joint or vertex positions"
        return result

    faces = mesh.obj_faces(assets / "Singing.obj")
    if not mesh.same_surface(cand["faces"], faces):
        result["failure"] = "character_mesh_topology: indexed faces do not match the supplied character"
        return result

    # Alignment.
    gt_to_ref, gt_fit = A.anchor_fit(gt_dump["anchor_rest"], gt_dump["anchor_posed"], obj)
    ref_joints = A.apply(gt_to_ref, gt_dump["joints"])
    anchor_to_ref, fit = A.anchor_fit(dump["anchor_rest"], dump["anchor_posed"], obj)
    if anchor_to_ref is None:
        result["failure"] = "final.blend gate: character_degenerate"
        return result
    facing = A.facing_fit(A.apply(anchor_to_ref, dump["joints"]), ref_joints)
    to_ref = facing @ anchor_to_ref
    static_raw = np.repeat(ref_joints[ANCHOR_INDEX:ANCHOR_INDEX + 1], N_REF, axis=0)
    static_facing = A.facing_fit(static_raw, ref_joints)
    fit["facing_degrees"] = float(np.degrees(np.arctan2(facing[1, 0], facing[0, 0])))
    fit["reference_fit"] = gt_fit
    result["alignment"] = fit

    weights = cand.get("weights") or {}
    if not cand.get("armature_modifier_uses_vertex_groups") or not weights.get("vertices_with_deform_weight"):
        result["failure"] = "the character carries no deforming vertex-group weight"
        return result
    verts = A.apply(to_ref, dump["sample_vertices"])
    base = A.apply(to_ref, dump["anchor_posed"])
    motion = float(np.linalg.norm(verts - base[None], axis=2).max() / height)
    result["max_vertex_motion"] = motion
    if not np.isfinite(motion) or motion < MIN_MOTION:
        result["failure"] = "the character does not move"
        return result
    skin = mesh.skin_motion(verts, A.apply(to_ref, dump["unbound_vertices"]),
                            A.apply(to_ref, dump["skin_vertices"]), height)
    result["skin_motion"] = skin
    if not skin["articulated"]:
        result["failure"] = "no distributed nonrigid motion attributable to armature skinning"
        return result

    # The preview is a render of final.blend through its scene camera.
    if not cand.get("scene_camera"):
        result["failure"] = "final.blend has no scene camera"
        return result
    scene_images, scene_masks = masks_of(cand_out, [f"scene_{i:02d}" for i in range(N_SAMPLES)])
    scene_silhouettes = [F.solid(mask) for mask in scene_masks]
    match = F.compare(preview_masks, scene_silhouettes)
    result["preview_vs_scene_camera"] = match
    if match["mean_iou"] < PREVIEW_MATCH_MIN:
        result["failure"] = (f"preview.mp4 does not match final.blend: mean silhouette IoU "
                             f"{match['mean_iou']:.3f} against its scene camera, under {PREVIEW_MATCH_MIN}")
        return result

    # Replay renders through the reference camera.
    names = [f"replay_{i:02d}" for i in range(N_SAMPLES)]
    items = list(zip(names, POSITIONS))
    cand_r, cand_r_out = replayer.run("render", trusted=False, cameras=camera_set(to_ref, spec, items))
    if cand_r.get("status") != "ok":
        raise RuntimeError(f"candidate render pass ended with {cand_r.get('status')}: {cand_r.get('gate')}")
    gt_r, gt_r_out = replayer.run("render", trusted=True, cameras=camera_set(
        gt_to_ref, spec, items + [("static", P_ANCHOR), ("held", P_ANCHOR)],
        {"static": static_facing @ gt_to_ref}))
    if gt_r.get("status") != "ok":
        raise RuntimeError(f"reference render pass ended with {gt_r.get('status')}: {gt_r.get('gate')}")
    cand_images, cand_masks = masks_of(cand_r_out, names)
    gt_images, gt_masks = masks_of(gt_r_out, names)
    _, (static_mask,) = masks_of(gt_r_out, ["static"])
    replay = F.compare(cand_masks, gt_masks, fit=False)
    replay_base = F.compare([static_mask] * N_SAMPLES, gt_masks, fit=False)
    replay_score = image_part(replay["ious"], replay_base["ious"])
    result["replay_match"] = {"score": replay_score, "mean_iou": replay["mean_iou"],
                              "baseline_mean_iou": replay_base["mean_iou"], "ious": replay["ious"],
                              "baseline_ious": replay_base["ious"]}

    _, (held_mask,) = masks_of(gt_r_out, ["held"])
    target_silhouettes = [F.solid(mask) for mask in gt_masks]
    video = F.compare(scene_silhouettes, target_silhouettes)
    video_base = F.compare([F.solid(held_mask)] * N_SAMPLES, target_silhouettes)
    video_score = image_part(video["ious"], video_base["ious"])
    result["video"] = {"source": "saved_camera_replay", "score": video_score,
                       "mean_iou": video["mean_iou"], "baseline_mean_iou": video_base["mean_iou"],
                       "transform": video["transform"], "ious": video["ious"], "baseline_ious": video_base["ious"]}

    # Skeleton.
    skel = S.score(A.apply(to_ref, dump["joints"]), ref_joints, A.apply(static_facing, static_raw), height)
    result["skeleton"] = skel

    # Judge.
    sheets = work / "sheets"
    sheets.mkdir()
    ref_frames = F.read_frames(assets / "reference_clean.mp4", POSITIONS)
    ref_masks = [F.character_mask(f) for f in ref_frames]
    width = gt_masks[0].shape[1]
    files = [
        review.grid([ref_frames[i] for i in SHEET], "Hidden clean reference video sampled frames", sheets / "reference.png"),
        review.grid(review.preview_tiles(preview_frames, preview_masks, SHEET),
                    "Submitted preview (one crop for the clip)", sheets / "preview.png"),
        review.grid([scene_images[i] for i in SHEET], "Saved-camera replay of final.blend", sheets / "replay.png"),
        review.pose_sheet([(f"pose_{n:02d}", ref_frames[i][:, :width], gt_images[i], cand_images[i],
                            gt_masks[i] | cand_masks[i] | ref_masks[i][:, :width]) for n, i in enumerate(POSES)],
                          sheets / "poses.png"),
    ]
    judge_score = None
    if judge is not None:
        reply = judge(review.prompt(), review.SCHEMA, [str(f) for f in files])
        verdicts = review.answers(reply)
        judge_score = sum(verdicts.values()) / len(verdicts)
        result["judge"] = {"answers": verdicts, "reason": reply.get("reason")}

    parts = {"video": video_score, "replay": replay_score, "skeleton": skel["skeleton_score"], "judge": judge_score}
    result.update({f"{k}_score": v for k, v in parts.items()})
    total = sum(WEIGHTS[k] * (v or 0.0) for k, v in parts.items())
    result["reward"] = float(min(1.0, max(0.0, total)))
    return result
