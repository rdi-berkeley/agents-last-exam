"""Inspect a candidate final.blend, re-render check frames and collect mask evidence (blender -b final.blend --python blend_probe.py -- <input_dir> <out_dir> <frames> <mask_frames>)."""

import json
import hashlib
import math
import os
import subprocess
import sys
from pathlib import Path

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from mask_graph import guide_modifier_groups, mask_expression_targets

argv = sys.argv[sys.argv.index("--") + 1:]
INPUT_DIR = Path(argv[0]).resolve()
OUT = Path(argv[1])
FRAMES = [int(x) for x in argv[2].split(",")] if len(argv) > 2 and argv[2] else []
MASK_FRAMES = [int(x) for x in argv[3].split(",")] if len(argv) > 3 and argv[3] else []
CANDIDATE = Path(argv[4])
ALLOWED_INPUT_FILES = {'plate_path.mp4', 'clip_a.mp4', 'client_brief.txt', 'clip_c.mp4', 'clip_b.mp4', 'lower_third_kerry.png', 'layout_marker_first_frame.png', 'brand_board.md'}
OUT.mkdir(parents=True, exist_ok=True)
report = {"ok": False, "errors": [], "blender": bpy.app.version_string,
          "probe_script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}


class CandidateProjectError(ValueError):
    pass


def load_candidate(path):
    with path.open("rb") as candidate_file:
        header = candidate_file.read(12)
    if not header.startswith((b"BLENDER", b"\x1f\x8b", b"\x28\xb5\x2f\xfd")):
        raise CandidateProjectError("final.blend has no Blender file signature")
    try:
        bpy.ops.wm.open_mainfile(filepath=str(path), load_ui=False)
    except RuntimeError as exc:
        message = str(exc).lower()
        if "file format is not supported" in message or "file is not a blend file" in message:
            raise CandidateProjectError(f"Blender rejected the candidate file format: {exc}") from exc
        raise


def norm(path: str) -> str:
    return os.path.abspath(bpy.path.abspath(path)) if path else ""


def inside_input(path: str) -> bool:
    raw = Path(path)
    return (raw.parent.resolve() == INPUT_DIR and raw.name in ALLOWED_INPUT_FILES
            and raw.is_file() and not any(p.is_symlink() for p in (raw, *raw.parents)))


def is_gray_image(path: str) -> bool:
    img = bpy.data.images.load(path, check_existing=False)
    try:
        px = np.empty(img.size[0] * img.size[1] * 4, dtype=np.float32)
        img.pixels.foreach_get(px)
        px = px.reshape(-1, 4)
        return bool(np.abs(px[:, 0] - px[:, 1]).max() < 0.02 and np.abs(px[:, 1] - px[:, 2]).max() < 0.02)
    finally:
        bpy.data.images.remove(img)


def strip_files(strip) -> list[tuple[str, str]]:
    if strip.type == "MOVIE":
        return [("movie", norm(strip.filepath))]
    if strip.type == "IMAGE":
        return [("image", norm(os.path.join(strip.directory, e.filename))) for e in strip.elements]
    if strip.type == "SOUND" and strip.sound:
        return [("sound", norm(strip.sound.filepath))]
    return []


def reachable_strips(scene) -> list[dict]:
    records = []

    def walk(sc, container, root_lo, root_hi, scale, offset, scene_path, trail, ancestors=()):
        for st in container.strips:
            chans = getattr(container, "channels", None)
            channel_mute = bool(chans[st.channel].mute) if chans is not None and st.channel < len(chans) else False
            if st.mute or channel_mute:
                continue
            first = (st.frame_final_start - offset) / scale
            last = (st.frame_final_end - 1 - offset) / scale
            lo = max(root_lo, math.ceil(min(first, last)))
            hi = min(root_hi, math.floor(max(first, last)) + 1)
            if lo >= hi:
                continue
            files = strip_files(st)
            records.append({
                "scene": sc.name, "name": st.name, "type": st.type,
                "start": lo, "end": hi, "mute": False, "channel_mute": False,
                "local_start": st.frame_final_start, "local_end": st.frame_final_end,
                "root_to_local_scale": scale, "root_to_local_offset": offset,
                "source_frame_offset_at_start": scale * lo + offset - st.frame_start + getattr(st, "animation_offset_start", 0),
                "path": trail + [st.name], "ancestors": ancestors,
                "files": [{"path": f, "name": Path(f).name, "in_input": inside_input(f)} for _, f in files],
            })
            if st.type == "META":
                walk(sc, st, lo, hi, scale, offset, scene_path, trail + [st.name], ancestors + ((sc.name, st.name),))
            elif st.type == "SCENE" and st.scene and st.scene_input == "SEQUENCER":
                child = st.scene
                if child.as_pointer() in scene_path or not child.sequence_editor:
                    continue
                if getattr(st, "use_reverse_frames", False):
                    child_scale = -scale
                    child_offset = child.frame_end - getattr(st, "animation_offset_end", 0) + st.frame_start - offset
                else:
                    child_scale = scale
                    child_offset = offset + child.frame_start + getattr(st, "animation_offset_start", 0) - st.frame_start
                walk(child, child.sequence_editor, lo, hi, child_scale, child_offset,
                     scene_path + (child.as_pointer(),), trail + [st.name, child.name], ancestors + ((sc.name, st.name),))

    if scene.sequence_editor and scene.render.use_sequencer:
        walk(scene, scene.sequence_editor, scene.frame_start, scene.frame_end + 1,
             1, 0, (scene.as_pointer(),), [scene.name])
    return records


try:
    load_candidate(CANDIDATE)
    if not bpy.data.filepath:
        raise RuntimeError("the candidate .blend did not load")
    sc = bpy.context.scene
    bpy.context.preferences.system.memory_cache_limit = 256
    for render_scene in bpy.data.scenes:
        if render_scene.sequence_editor:
            render_scene.sequence_editor.use_cache_raw = False
            render_scene.sequence_editor.use_cache_final = False
    dimensions = [int(value * sc.render.resolution_percentage / 100) for value in (sc.render.resolution_x, sc.render.resolution_y)]
    if dimensions != [1920, 1080] or not 750 <= sc.frame_end - sc.frame_start + 1 <= 754:
        raise CandidateProjectError("Candidate scene has incompatible render dimensions or duration")
    for ws in bpy.data.workspaces:
        if hasattr(ws, "sequencer_scene"):
            ws.sequencer_scene = sc
    report["scene"] = {
        "name": sc.name,
        "resolution": [sc.render.resolution_x, sc.render.resolution_y, sc.render.resolution_percentage],
        "pixel_aspect": [sc.render.pixel_aspect_x, sc.render.pixel_aspect_y],
        "fps": sc.render.fps / sc.render.fps_base,
        "frame_start": sc.frame_start,
        "frame_end": sc.frame_end,
        "use_sequencer": sc.render.use_sequencer,
        "use_compositing": sc.render.use_compositing,
    }
    strips = []
    pictures = []
    for s_sc in bpy.data.scenes:
        if not s_sc.sequence_editor:
            continue
        for st in s_sc.sequence_editor.strips_all:
            files = strip_files(st)
            mods = []
            for md in getattr(st, "modifiers", []):
                info = {"type": md.type, "mute": getattr(md, "mute", False)}
                if md.type == "MASK":
                    info["input"] = md.input_mask_type
                    info["mask_id"] = md.input_mask_id.name if md.input_mask_id else None
                    info["mask_strip"] = md.input_mask_strip.name if md.input_mask_strip else None
                mods.append(info)
            chans = getattr(s_sc.sequence_editor, "channels", None)
            chan_mute = bool(chans[st.channel].mute) if chans is not None and st.channel < len(chans) else False
            strips.append({
                "scene": s_sc.name, "name": st.name, "type": st.type, "channel": st.channel,
                "start": st.frame_final_start, "end": st.frame_final_end, "mute": st.mute, "channel_mute": chan_mute, "modifiers": mods,
                "files": [{"path": f, "name": Path(f).name, "in_input": inside_input(f)} for _, f in files],
            })
            pictures += files
    image_violations = []
    for img in bpy.data.images:
        if img.source in ("FILE", "SEQUENCE", "MOVIE") and img.filepath:
            pictures.append(("movie" if img.source == "MOVIE" else "image", norm(img.filepath)))
        if img.users > 0 and img.source == "GENERATED" and img.type not in ("RENDER_RESULT", "COMPOSITING"):
            image_violations.append({"path": img.name, "reason": "generated image embeds unapproved picture/matte"})
        if img.users > 0 and img.packed_file:
            path = norm(img.filepath)
            if not inside_input(path) or hashlib.sha256(bytes(img.packed_file.data)).hexdigest() != hashlib.sha256(Path(path).read_bytes()).hexdigest():
                image_violations.append({"path": img.name, "reason": "packed picture differs from supplied input"})
    for clip in bpy.data.movieclips:
        pictures.append(("movie", norm(clip.filepath)))
    report["strips"] = strips
    report["reachable_strips"] = reachable_strips(sc)
    report["masks"] = [{"name": m.name, "users": m.users, "layers": len(m.layers),
                        "splines": sum(len(l.splines) for l in m.layers),
                        "points": sum(len(sp.points) for l in m.layers for sp in l.splines),
                        "animated": bool(m.animation_data and m.animation_data.action)} for m in bpy.data.masks]
    nodes = []
    for s_sc in bpy.data.scenes:
        tree = getattr(s_sc, "compositing_node_group", None) or getattr(s_sc, "node_tree", None)
        if tree:
            nodes += [{"scene": s_sc.name, "type": n.bl_idname, "mask": getattr(getattr(n, "mask", None), "name", None)} for n in tree.nodes]
    report["compositor_nodes"] = nodes

    violations = image_violations
    checked = {}
    for kind, path in sorted(set(pictures)):
        if inside_input(path):
            continue
        violations.append({"path": path, "reason": "media is not one of the supplied original input files"})
    report["external_pictures_checked"] = len(checked)
    report["picture_violations"] = violations

    r = sc.render
    if hasattr(r.image_settings, "media_type"):
        r.image_settings.media_type = "IMAGE"
    r.image_settings.file_format = "PNG"
    r.image_settings.color_mode = "RGB"
    rendered = []
    for f in FRAMES:
        sc.frame_set(sc.frame_start + f)
        r.filepath = str(OUT / f"rerender_{f:04d}.png")
        bpy.ops.render.render(write_still=True, scene=sc.name)
        rendered.append(f)
    report["rerendered"] = rendered

    def render_to(f: int, name: str) -> None:
        sc.frame_set(sc.frame_start + f)
        r.filepath = str(OUT / name)
        bpy.ops.render.render(write_still=True, scene=sc.name)

    for f in MASK_FRAMES:
        render_to(f, f"maskon_{f:04d}.png")

    # Mask evidence: re-render the check frames with each Mask use (strip MASK modifier or compositor Mask node) muted on its own,
    # so the grader can tell whether a live mask shapes the composited guides.
    uses = []
    # Inspect the active rendering graph. Unused scenes are authoring data, not part of the delivery.
    reachable = report["reachable_strips"]
    strip_keys = {(record["scene"], record["name"]) for record in reachable}
    scene_names = {sc.name} | {record["scene"] for record in reachable}
    for record in reachable:
        if record["type"] == "SCENE":
            parent = bpy.data.scenes.get(record["scene"])
            child_strip = parent.sequence_editor.strips_all.get(record["name"]) if parent and parent.sequence_editor else None
            if child_strip and child_strip.scene:
                scene_names.add(child_strip.scene.name)

    def nodes_recursive(tree, trail=()):
        if tree is None or tree.as_pointer() in trail:
            return
        for node in tree.nodes:
            yield node
            child_tree = getattr(node, "node_tree", None)
            if child_tree:
                yield from nodes_recursive(child_tree, trail + (tree.as_pointer(),))

    # Compositor render-layer scene dependencies can introduce additional active scenes.
    pending = list(scene_names)
    while pending:
        current = bpy.data.scenes.get(pending.pop())
        if current is None or not current.render.use_compositing:
            continue
        tree = getattr(current, "compositing_node_group", None) or getattr(current, "node_tree", None)
        for node in nodes_recursive(tree):
            child_scene = getattr(node, "scene", None)
            if isinstance(child_scene, bpy.types.Scene) and child_scene.name not in scene_names:
                scene_names.add(child_scene.name)
                pending.append(child_scene.name)
    for s_sc in list(bpy.data.scenes):
        if s_sc.name not in scene_names:
            continue
        if s_sc.sequence_editor:
            for st in s_sc.sequence_editor.strips_all:
                if (s_sc.name, st.name) not in strip_keys:
                    continue
                if st.type == "MASK" and st.mask is not None:
                    uses.append({"kind": "mask_strip", "scene": s_sc, "owner": st, "strip": st, "mask": st.mask})
                for md in getattr(st, "modifiers", []):
                    if md.type != "MASK":
                        continue
                    mk = md.input_mask_id if md.input_mask_type == "ID" else (
                        md.input_mask_strip.mask if md.input_mask_strip is not None and md.input_mask_strip.type == "MASK" else None)
                    if mk is not None:
                        uses.append({"kind": "modifier", "scene": s_sc, "owner": md, "strip": st, "mask": mk})
        tree = getattr(s_sc, "compositing_node_group", None) or getattr(s_sc, "node_tree", None)
        if tree and s_sc.render.use_compositing:
            for n in nodes_recursive(tree):
                if n.bl_idname == "CompositorNodeMask" and getattr(n, "mask", None) is not None:
                    uses.append({"kind": "node", "scene": s_sc, "owner": n, "strip": None, "mask": n.mask})
    live = lambda u: not getattr(u["owner"], "mute", False) and (u["strip"] is None or not u["strip"].mute)
    uses = list({(use["kind"], use["owner"].as_pointer()): use for use in uses}.values())
    uses = sorted(uses, key=lambda u: (not live(u), -sum(len(sp.points) for l in u["mask"].layers for sp in l.splines)))

    records = []
    for i, u in enumerate(uses):
        us = u["scene"]
        owner, was = u["owner"], u["owner"].mute
        try:
            owner.mute = True
            for f in MASK_FRAMES:
                render_to(f, f"maskmute_{i:02d}_{f:04d}.png")
        finally:
            owner.mute = was
        records.append({"index": i, "kind": u["kind"], "scene": us.name, "owner": u["owner"].name, "mask": u["mask"].name,
                        "strip": u["strip"].name if u["strip"] is not None else None, "live": live(u),
                        "canvas": [us.render.resolution_x, us.render.resolution_y], "bypass_modes": ["maskmute"]})
        if u["kind"] == "mask_strip":
            original_mask = owner.mask
            constant_mask = bpy.data.masks.new("EvaluatorConstantMask")
            try:
                owner.mask = constant_mask
                for frame_index in MASK_FRAMES:
                    render_to(frame_index, f"maskzero_{i:02d}_{frame_index:04d}.png")
                layer = constant_mask.layers.new(name="Constant")
                spline = layer.splines.new()
                spline.points.add(3)
                spline.use_cyclic = True
                spline.use_fill = True
                for point, coordinate in zip(spline.points, ((-10, -10), (10, -10), (10, 10), (-10, 10))):
                    point.co = coordinate
                    point.handle_type = "VECTOR"
                for frame_index in MASK_FRAMES:
                    render_to(frame_index, f"maskone_{i:02d}_{frame_index:04d}.png")
                records[-1]["bypass_modes"].extend(["maskzero", "maskone"])
            finally:
                owner.mask = original_mask
                bpy.data.masks.remove(constant_mask)
        if u["kind"] == "node":
            # Node muting can remove the foreground rather than reveal the unmasked source.
            # Test both constant-alpha extremes without changing the saved project.
            tree = owner.id_data
            links = [(link.from_socket, link.to_socket) for socket in owner.outputs for link in list(socket.links)]
            value = tree.nodes.new("ShaderNodeValue")
            try:
                for socket in owner.outputs:
                    for link in list(socket.links):
                        tree.links.remove(link)
                for _, destination in links:
                    tree.links.new(value.outputs[0], destination)
                for alpha, prefix in ((0.0, "maskzero"), (1.0, "maskone")):
                    value.outputs[0].default_value = alpha
                    for f in MASK_FRAMES:
                        render_to(f, f"{prefix}_{i:02d}_{f:04d}.png")
                    records[-1]["bypass_modes"].append(prefix)
            finally:
                tree.nodes.remove(value)
                for source, destination in links:
                    tree.links.new(source, destination)
    # Redundant guide modifiers can hide each other's individual bypass effect.
    # Bypass them collectively while preserving independent plate holdouts.
    for guide_uses in guide_modifier_groups(reachable, filter(live, uses)):
        i = len(records)
        states = [(u["owner"], u["owner"].mute) for u in guide_uses]
        try:
            for owner, _ in states:
                owner.mute = True
            for f in MASK_FRAMES:
                render_to(f, f"maskmute_{i:02d}_{f:04d}.png")
        finally:
            for owner, was in states:
                owner.mute = was
        records.append({"index": i, "kind": "modifier_group", "mask": [u["mask"].name for u in guide_uses],
                        "live": True, "bypass_modes": ["maskmute"], "canvas": [sc.render.resolution_x, sc.render.resolution_y]})
    roots = []
    for scene_name in sorted(scene_names):
        render_scene = bpy.data.scenes[scene_name]
        if render_scene.render.use_compositing:
            tree = getattr(render_scene, "compositing_node_group", None) or getattr(render_scene, "node_tree", None)
            roots.append((render_scene, tree))
    for expression in mask_expression_targets(roots):
        socket = expression["socket"]
        tree = expression["owner"].id_data
        destinations = [link.to_socket for link in socket.links]
        value = tree.nodes.new("ShaderNodeValue")
        index = len(records)
        try:
            for link in list(socket.links):
                tree.links.remove(link)
            for destination in destinations:
                tree.links.new(value.outputs[0], destination)
            for alpha, prefix in ((0.0, "maskzero"), (1.0, "maskone")):
                value.outputs[0].default_value = alpha
                for frame_index in MASK_FRAMES:
                    render_to(frame_index, f"{prefix}_{index:02d}_{frame_index:04d}.png")
        finally:
            tree.nodes.remove(value)
            for destination in destinations:
                tree.links.new(socket, destination)
        records.append({"index": index, "kind": "mask_expression", "owner": expression["owner"].name,
                        "mask": [mask.name for mask in expression["masks"]], "live": True,
                        "bypass_modes": ["maskzero", "maskone"],
                        "canvas": [sc.render.resolution_x, sc.render.resolution_y]})
    report["mask_check"] = {"frames": MASK_FRAMES, "uses": records, "uses_found": len(uses),
                            "rendering_scenes": sorted(scene_names), "truncated": False}

    # Evaluate the saved project's full timeline independently of submitted posters/video.
    report["ok"] = False
    subprocess.run([bpy.app.binary_path, "--factory-startup", "--disable-autoexec", "-b", "-t", "4",
                    "--python-exit-code", "23", "--python", str(Path(__file__).with_name("native_replay.py")),
                    "--", str(CANDIDATE), str(OUT)], check=True, timeout=1800)
    report["full_replay"] = json.loads((OUT / "native_replay.json").read_text())
    report["ok"] = True

except CandidateProjectError as exc:
    report["ok"] = False
    report["failure_kind"] = "candidate_invalid"
    report["errors"].append(str(exc))

(OUT / "blend_probe.json").write_text(json.dumps(report, indent=1))
print("BLEND_PROBE_DONE", report["ok"])
