"""Build-time smoke test of Blender, run as the agent: OBJ import, armature with automatic weights,
an EEVEE and a Workbench frame, and a short H.264 MP4 through Blender's FFmpeg output."""
import os
import sys

import bpy

obj, out = sys.argv[sys.argv.index("--") + 1:][:2]
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.wm.obj_import(filepath=obj)
mesh = [o for o in bpy.data.objects if o.type == "MESH"][0]
assert len(mesh.data.vertices) == 1113
data = bpy.data.armatures.new("Rig")
rig = bpy.data.objects.new("Rig", data)
bpy.context.scene.collection.objects.link(rig)
bpy.context.view_layer.objects.active = rig
bpy.ops.object.mode_set(mode="EDIT")
for name, head, tail in (("pelvis", (0, 0, 85), (0, 0, 100)), ("spine", (0, 0, 100), (0, 0, 125))):
    bone = data.edit_bones.new(name)
    bone.head, bone.tail = head, tail
data.edit_bones["spine"].parent = data.edit_bones["pelvis"]
bpy.ops.object.mode_set(mode="OBJECT")
bpy.ops.object.select_all(action="DESELECT")
mesh.select_set(True)
rig.select_set(True)
bpy.context.view_layer.objects.active = rig
bpy.ops.object.parent_set(type="ARMATURE_AUTO")
assert any(g.weight > 0 for v in mesh.data.vertices for g in v.groups), "no automatic weights"
scene = bpy.context.scene
cam = bpy.data.objects.new("Camera", bpy.data.cameras.new("Camera"))
scene.collection.objects.link(cam)
cam.location, cam.rotation_euler = (0, -400, 90), (1.5708, 0, 0)
scene.camera = cam
light = bpy.data.objects.new("Sun", bpy.data.lights.new("Sun", "SUN"))
scene.collection.objects.link(light)
scene.render.resolution_x, scene.render.resolution_y = 128, 128
scene.render.image_settings.media_type = "IMAGE"
scene.render.image_settings.file_format = "PNG"
for engine, name in (("BLENDER_EEVEE", "eevee"), ("BLENDER_WORKBENCH", "workbench")):
    scene.render.engine = engine
    scene.render.filepath = os.path.join(out, f"{name}.png")
    bpy.ops.render.render(write_still=True)
scene.frame_start, scene.frame_end = 1, 4
scene.render.image_settings.media_type = "VIDEO"
scene.render.image_settings.file_format = "FFMPEG"
scene.render.ffmpeg.format = "MPEG4"
scene.render.ffmpeg.codec = "H264"
scene.render.filepath = os.path.join(out, "clip_")
bpy.ops.render.render(animation=True)
movies = [f for f in os.listdir(out) if f.startswith("clip_") and f.endswith(".mp4")]
assert len(movies) == 1, movies
os.rename(os.path.join(out, movies[0]), os.path.join(out, "clip.mp4"))
print("SMOKE_OK")
