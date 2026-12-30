"""Replay a Blender file and dump raw evidence; runs inside Blender 5.0.1.

    blender -b [<final.blend>] --factory-startup --disable-autoexec -noaudio --python replay.py -- \
        --mode dump|render --out DIR --anchor anchor.npy [--fbx Singing.fbx] [--cameras cameras.json]

The verifier runs it on a delivered file as the unprivileged account nobody, with nothing of the
reference in reach: its inputs are the file, the input OBJ's vertex positions (to recognise the
character) and, for renders, camera placements the verifier computed. It computes no score: it
writes report.json (what it found, the gate facts), dump.npz and PNG renders, which the
verifier scores in its own process. The reference animation goes through the same script.

- The character is the mesh object, in the view layer, with the input's 1113 vertices that an
  enabled Armature modifier deforms (the first such modifier names the armature); the 19
  required bones are found on that armature by exact name (aliases only for the reference).
- Time base: the span of the armature's contributing active action and enabled NLA strips
  within the scene's frame range; the scene range when the armature has neither.
  Normalised position p is frame round(t0 + p * (t1 - t0)).
- dump: joint heads of the 19 bones at the 409 reference frames (p = k / 408); the character's
  indexed faces and evaluated vertices with and without skinning at the 46 sample positions
  (p = k / 45), and deformed vertices at the anchor p = 44/408 (the
  input OBJ is reference frame index 44); its undeformed vertices placed by its object transform
  at the anchor; vertex-group weights of deforming bones; Workbench renders of the character
  alone through the file's own scene camera at the 46 samples (its aspect, longer side 512).
- render: Workbench renders of the character alone through the cameras listed in cameras.json
  (position, camera-to-world matrix in this file's world), transparent background.
Dumps use the viewport depsgraph (the character and its armature made visible there) with
modifiers that change the vertex count switched off; renders use the render settings.
"""

import argparse
import json
import math
import sys
import traceback
from pathlib import Path

import bpy
import numpy as np
from mathutils import Matrix

REQUIRED = [
    "pelvis", "spine", "chest", "neck", "head",
    "clavicle.L", "upper_arm.L", "lower_arm.L", "hand.L",
    "clavicle.R", "upper_arm.R", "lower_arm.R", "hand.R",
    "thigh.L", "shin.L", "foot.L", "thigh.R", "shin.R", "foot.R",
]
ALIASES = {
    "pelvis": ["Bip001_Pelvis", "Pelvis", "Hips", "hips", "Hip", "hip", "mixamorig:Hips", "Root", "root"],
    "spine": ["Bip001_Spine", "Spine", "Spine1", "spine1", "mixamorig:Spine"],
    "chest": ["Bip001_Spine1", "Chest", "Spine2", "spine2", "UpperChest", "upper_chest", "mixamorig:Spine1", "mixamorig:Spine2"],
    "neck": ["Bip001_Neck", "Neck", "mixamorig:Neck"],
    "head": ["Bip001_Head", "Head", "mixamorig:Head"],
    "clavicle.L": ["Bip001_L_Clavicle", "Clavicle.L", "ShoulderL", "Shoulder.L", "shoulder.L", "LeftShoulder", "mixamorig:LeftShoulder"],
    "upper_arm.L": ["Bip001_L_UpperArm", "UpperArm.L", "UpperArmL", "upper_arm.l", "LeftUpperArm", "Left_UpperArm", "mixamorig:LeftArm"],
    "lower_arm.L": ["Bip001_L_Forearm", "LowerArm.L", "ForearmL", "Forearm.L", "forearm.L", "LeftForeArm", "Left_Forearm", "mixamorig:LeftForeArm"],
    "hand.L": ["Bip001_L_Hand", "Hand.L", "HandL", "LeftHand", "Left_Hand", "mixamorig:LeftHand"],
    "clavicle.R": ["Bip001_R_Clavicle", "Clavicle.R", "ShoulderR", "Shoulder.R", "shoulder.R", "RightShoulder", "mixamorig:RightShoulder"],
    "upper_arm.R": ["Bip001_R_UpperArm", "UpperArm.R", "UpperArmR", "upper_arm.r", "RightUpperArm", "Right_UpperArm", "mixamorig:RightArm"],
    "lower_arm.R": ["Bip001_R_Forearm", "LowerArm.R", "ForearmR", "Forearm.R", "forearm.R", "RightForeArm", "Right_Forearm", "mixamorig:RightForeArm"],
    "hand.R": ["Bip001_R_Hand", "Hand.R", "HandR", "RightHand", "Right_Hand", "mixamorig:RightHand"],
    "thigh.L": ["Bip001_L_Thigh", "Thigh.L", "ThighL", "UpperLeg.L", "upper_leg.L", "LeftUpLeg", "Left_UpperLeg", "mixamorig:LeftUpLeg"],
    "shin.L": ["Bip001_L_Calf", "Shin.L", "Calf.L", "LowerLeg.L", "lower_leg.L", "LeftLeg", "Left_LowerLeg", "mixamorig:LeftLeg"],
    "foot.L": ["Bip001_L_Foot", "Foot.L", "FootL", "LeftFoot", "Left_Foot", "mixamorig:LeftFoot"],
    "thigh.R": ["Bip001_R_Thigh", "Thigh.R", "ThighR", "UpperLeg.R", "upper_leg.R", "RightUpLeg", "Right_UpperLeg", "mixamorig:RightUpLeg"],
    "shin.R": ["Bip001_R_Calf", "Shin.R", "Calf.R", "LowerLeg.R", "lower_leg.R", "RightLeg", "Right_LowerLeg", "mixamorig:RightLeg"],
    "foot.R": ["Bip001_R_Foot", "Foot.R", "FootR", "RightFoot", "Right_Foot", "mixamorig:RightFoot"],
}
N_REF = 409            # reference frames (video frames 0..408 = FBX frames 1..409)
N_SAMPLES = 46         # sample positions k / 45 for the image comparisons
ANCHOR_INDEX = 44      # the input OBJ is reference frame index 44
SCENE_RENDER_SIDE = 512
CLAY = (0.72, 0.72, 0.74)


class Gate(Exception):
    """A delivered file that cannot be scored (a gate failure, not a verifier error)."""


def parse() -> argparse.Namespace:
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=("dump", "render"), required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--anchor", required=True)
    parser.add_argument("--cameras")
    parser.add_argument("--fbx")
    return parser.parse_args(argv)


def positions(n: int) -> list[float]:
    return [k / (n - 1) for k in range(n)]


def load_fbx(path: str) -> None:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.fbx(filepath=path)
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = 1, N_REF
    scene.render.fps, scene.render.fps_base = 30, 1.0


def find_character(view_layer, n_vertices: int):
    found = []
    for obj in view_layer.objects:
        if obj.type != "MESH" or len(obj.data.vertices) != n_vertices:
            continue
        mods = [m for m in obj.modifiers if m.type == "ARMATURE" and m.object is not None
                and m.object.type == "ARMATURE" and m.show_render]
        found.append((obj, mods))
    if not found:
        raise Gate("character_mesh_missing")
    driven = [(o, m) for o, m in found if m]
    if not driven:
        raise Gate("mesh_not_driven_by_armature")
    driven.sort(key=lambda om: (om[0].hide_render, om[0].name))
    return driven[0][0], driven[0][1][0]


def bone_mapping(armature, reference=False) -> tuple[dict, list]:
    names = {b.name for b in armature.data.bones}
    mapping, missing = {}, []
    for required in REQUIRED:
        accepted = [required] + (ALIASES[required] if reference else [])
        match = next((name for name in accepted if name in names), None)
        if match is None:
            missing.append(required)
        else:
            mapping[required] = match
    return mapping, missing


def time_base(scene, armature) -> tuple[float, float, str]:
    s0, s1 = float(scene.frame_start), float(scene.frame_end)
    ad = armature.animation_data
    if ad is None:
        return s0, s1, "scene"

    tracks = ad.nla_tracks if ad.use_nla else ()
    solo = any(track.is_solo for track in tracks)
    spans = []
    # Solo suppresses the active action. In tweak mode the edited action's
    # scene-time range comes from its strip, not its local keyframe numbers.
    if ad.action is not None and not solo and not ad.use_tweak_mode and (
            not tracks or ad.action_influence > 0):
        first, last = ad.action.frame_range
        spans.append((float(first), float(last), "action"))
    for track in tracks:
        if track.mute or (solo and not track.is_solo):
            continue
        for strip in track.strips:
            if not strip.mute:
                spans.append((float(strip.frame_start), float(strip.frame_end), "nla"))
    if not spans:
        return s0, s1, "scene"

    # A strip wholly outside playback must not move the first or last sample.
    visible = [(max(s0, a), min(s1, b), kind) for a, b, kind in spans if a <= s1 and b >= s0]
    if not visible:
        raise Gate("invalid_frame_range")
    source = "+".join(sorted({kind for _, _, kind in visible}))
    return min(a for a, _, _ in visible), max(b for _, b, _ in visible), source


def set_frame(scene, t0: float, t1: float, p: float) -> int:
    frame = int(round(t0 + p * (t1 - t0)))
    scene.frame_set(frame)
    return frame


def world_vertices(obj, depsgraph) -> np.ndarray:
    ev = obj.evaluated_get(depsgraph)
    mesh = ev.data
    n = len(mesh.vertices)
    co = np.empty(n * 3, dtype=np.float32)
    mesh.vertices.foreach_get("co", co)
    m = np.array(ev.matrix_world, dtype=np.float64)
    return co.reshape(n, 3).astype(np.float64) @ m[:3, :3].T + m[:3, 3]


def joint_heads(armature, mapping: dict, depsgraph) -> np.ndarray:
    ev = armature.evaluated_get(depsgraph)
    mw = ev.matrix_world
    return np.array([list(mw @ ev.pose.bones[mapping[r]].head) for r in REQUIRED], dtype=np.float64)


def skin_samples(character, modifiers, fixed_axes, count):
    """Probe full geometry without skin, then skin alone on the base geometry."""
    active = [modifier for modifier in modifiers if modifier.show_viewport]
    other = [mod for mod in character.modifiers if mod.show_viewport and mod not in active]
    keys = character.data.shape_keys
    muted = [key for key in keys.key_blocks if key != keys.reference_key and not key.mute] if keys else []
    envelopes = [mod for mod in active if mod.use_bone_envelopes]
    try:
        for modifier in active:
            modifier.show_viewport = False
        unbound = world_vertices(character, bpy.context.evaluated_depsgraph_get())
        if len(unbound) != count:
            raise Gate("character_not_evaluable")
        for modifier in active:
            modifier.show_viewport = True
        for mod in other:
            mod.show_viewport = False
        for key in muted:
            key.mute = True
        for mod in envelopes:
            mod.use_bone_envelopes = False
        evaluated = character.evaluated_get(bpy.context.evaluated_depsgraph_get())
        if len(evaluated.data.vertices) != count:
            raise Gate("character_not_evaluable")
        coords = np.empty(count * 3, dtype=np.float32)
        evaluated.data.vertices.foreach_get("co", coords)
        return coords.reshape(-1, 3) @ fixed_axes.T, unbound
    finally:
        for modifier in active + other:
            modifier.show_viewport = True
        for key in muted:
            key.mute = False
        for mod in envelopes:
            mod.use_bone_envelopes = True
        bpy.context.view_layer.update()


def weight_facts(character, armature) -> dict:
    deform = {b.name for b in armature.data.bones if b.use_deform}
    index = {g.index: g.name for g in character.vertex_groups}
    weighted = set()
    vertices_weighted = 0
    for v in character.data.vertices:
        hit = False
        for g in v.groups:
            name = index.get(g.group)
            if name in deform and g.weight > 1e-6:
                weighted.add(name)
                hit = True
        vertices_weighted += hit
    return {"deforming_groups_with_weight": sorted(weighted),
            "vertices_with_deform_weight": vertices_weighted}


def setup_workbench(scene, character, width: int, height: int) -> None:
    r = scene.render
    r.engine = "BLENDER_WORKBENCH"
    r.resolution_x, r.resolution_y, r.resolution_percentage = width, height, 100
    r.pixel_aspect_x = r.pixel_aspect_y = 1.0
    r.film_transparent = True
    r.use_compositing = False
    r.use_sequencer = False
    r.use_border = False
    r.use_multiview = False
    r.use_motion_blur = False
    r.use_stamp = False  # the file's burn-in text (a note to the Judge) stays out of the renders
    if hasattr(r.image_settings, "media_type"):
        r.image_settings.media_type = "IMAGE"
    r.image_settings.file_format = "PNG"
    r.image_settings.color_mode = "RGBA"
    r.image_settings.color_depth = "8"
    shading = scene.display.shading
    shading.light = "STUDIO"
    shading.color_type = "SINGLE"
    shading.single_color = CLAY
    shading.show_shadows = False
    shading.show_cavity = False
    shading.show_object_outline = False
    shading.show_xray = False
    scene.display.render_aa = "8"
    scene.view_settings.view_transform = "Standard"
    scene.view_settings.look = "None"
    scene.view_settings.exposure = 0.0
    scene.view_settings.gamma = 1.0
    for obj in scene.objects:
        obj.hide_render = obj is not character
    character.hide_render = False
    if hasattr(character, "visible_camera"):
        character.visible_camera = True
    for coll in character.users_collection:
        coll.hide_render = False


def render(scene, path: Path) -> None:
    scene.render.filepath = str(path)
    bpy.ops.render.render(write_still=True)


def make_camera(scene, spec: dict):
    data = bpy.data.cameras.new("ALEReplayCamera")
    data.type = "PERSP"
    data.lens = spec["lens"]
    data.sensor_width = spec["sensor_width"]
    data.sensor_fit = "AUTO"
    data.shift_x, data.shift_y = spec["shift_x"], spec["shift_y"]
    data.clip_start, data.clip_end = spec["clip_start"], spec["clip_end"]
    cam = bpy.data.objects.new("ALEReplayCamera", data)
    scene.collection.objects.link(cam)
    return cam


def run(args, report: dict) -> None:
    out = Path(args.out)
    anchor = np.load(args.anchor).astype(np.float64)
    scene = bpy.context.scene
    view_layer = bpy.context.view_layer
    r = scene.render
    rx = r.resolution_x * r.resolution_percentage / 100.0 * r.pixel_aspect_x
    ry = r.resolution_y * r.resolution_percentage / 100.0 * r.pixel_aspect_y
    report["scene"] = {"name": scene.name, "frame_start": scene.frame_start, "frame_end": scene.frame_end,
                       "fps": scene.render.fps / scene.render.fps_base,
                       "camera": scene.camera.name if scene.camera else None, "resolution": [rx, ry]}

    character, modifier = find_character(view_layer, len(anchor))
    armature = modifier.object
    # Objects hidden in the viewport are left out of the (viewport) evaluation the dumps use.
    for obj in (character, armature):
        obj.hide_viewport = False
        obj.hide_set(False, view_layer=view_layer)
        for coll in obj.users_collection:
            coll.hide_viewport = False
    report["character"] = character.name
    report["armature"] = armature.name
    mapping, missing = bone_mapping(armature, reference=bool(args.fbx))
    report["bone_mapping"] = mapping
    if missing:
        report["missing_bones"] = missing
        raise Gate("missing_required_bones")
    if not bpy.data.actions:
        raise Gate("missing_animation_data")
    t0, t1, source = time_base(scene, armature)
    report["time_base"] = {"start": t0, "end": t1, "source": source}
    if not (math.isfinite(t0) and math.isfinite(t1)) or t1 - t0 < 1.0:
        raise Gate("invalid_frame_range")

    if args.mode == "render":
        spec = json.loads(Path(args.cameras).read_text())
        width, height = spec["resolution"]
        setup_workbench(scene, character, width, height)
        cam = make_camera(scene, spec)
        scene.camera = cam
        for item in spec["renders"]:
            set_frame(scene, t0, t1, float(item["position"]))
            scene.camera = cam
            cam.matrix_world = Matrix(item["matrix"])
            render(scene, out / f"{item['name']}.png")
        return

    report["faces"] = [list(face.vertices) for face in character.data.polygons]
    report["weights"] = weight_facts(character, armature)
    modifiers = [mod for mod in character.modifiers if mod.type == "ARMATURE"]
    for mod in modifiers:
        mod.show_viewport = mod.show_render
    group_mods = [mod for mod in modifiers if mod.object == armature and mod.use_vertex_groups and mod.show_render]
    report["armature_modifier_uses_vertex_groups"] = bool(group_mods)
    depsgraph = bpy.context.evaluated_depsgraph_get()
    if len(character.evaluated_get(depsgraph).data.vertices) != len(anchor):
        for m in character.modifiers:
            if m.type != "ARMATURE":
                m.show_viewport = False
        depsgraph = bpy.context.evaluated_depsgraph_get()
        report["topology_modifiers_off_for_dump"] = True

    p_anchor = ANCHOR_INDEX / (N_REF - 1)
    report["anchor_frame"] = set_frame(scene, t0, t1, p_anchor)
    posed = world_vertices(character, depsgraph)
    if len(posed) != len(anchor):
        raise Gate("character_not_evaluable")
    base = np.empty(len(anchor) * 3, dtype=np.float32)
    character.data.vertices.foreach_get("co", base)
    mw = np.array(character.evaluated_get(depsgraph).matrix_world, dtype=np.float64)
    rest = base.reshape(-1, 3).astype(np.float64) @ mw[:3, :3].T + mw[:3, 3]

    joints = np.zeros((N_REF, len(REQUIRED), 3))
    for k in range(N_REF):
        set_frame(scene, t0, t1, k / (N_REF - 1))
        joints[k] = joint_heads(armature, mapping, depsgraph)
    sample_vertices = np.zeros((N_SAMPLES, len(anchor), 3))
    skin_vertices = np.empty_like(sample_vertices)
    unbound_vertices = np.empty_like(sample_vertices)
    frames = []
    for i, p in enumerate(positions(N_SAMPLES)):
        frames.append(set_frame(scene, t0, t1, p))
        current = world_vertices(character, depsgraph)
        if len(current) != len(anchor):
            raise Gate("character_not_evaluable")
        sample_vertices[i] = current
        skin_vertices[i], unbound_vertices[i] = skin_samples(character, group_mods, mw[:3, :3], len(anchor))
    report["sample_frames"] = frames
    np.savez_compressed(out / "dump.npz", joints=joints, sample_vertices=sample_vertices,
                        skin_vertices=skin_vertices, unbound_vertices=unbound_vertices,
                        anchor_posed=posed, anchor_rest=rest)

    # The file's own scene camera, at its aspect ratio, for the preview check.
    agent_camera = scene.camera
    if agent_camera is None or agent_camera.type != "CAMERA":
        report["scene_camera"] = None
        return
    report["scene_camera"] = agent_camera.name
    side = max(rx, ry, 1e-6)
    setup_workbench(scene, character, max(8, round(SCENE_RENDER_SIDE * rx / side)),
                    max(8, round(SCENE_RENDER_SIDE * ry / side)))
    for i, p in enumerate(positions(N_SAMPLES)):
        set_frame(scene, t0, t1, p)
        render(scene, out / f"scene_{i:02d}.png")


def main() -> int:
    args = parse()
    out = Path(args.out)
    report: dict = {"status": "started"}
    (out / "started").write_text("1")
    try:
        if args.fbx:
            load_fbx(args.fbx)
        elif not bpy.data.filepath:
            raise Gate("blend_unreadable")
        run(args, report)
        report["status"] = "ok"
    except Gate as gate:
        report["status"] = "gate"
        report["gate"] = str(gate)
    except Exception:  # a verifier error: the parent raises it
        report["status"] = "error"
        report["traceback"] = traceback.format_exc()
    (out / "report.json").write_text(json.dumps(report, indent=1, default=str))
    return 0


if __name__ == "__main__":
    main()
