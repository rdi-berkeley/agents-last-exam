"""Import the reference FBX, rename the 19 bones, save final.blend with the reference camera, render all frames.
usage: blender -b --factory-startup --python live.py -- <Singing.fbx> <final.blend> <frames dir>"""
import os
import sys

import bpy
from mathutils import Euler, Vector

fbx, blend, frames = sys.argv[sys.argv.index("--") + 1:][:3]
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.fbx(filepath=fbx)
rig = [o for o in bpy.data.objects if o.type == "ARMATURE"][0]
names = {"Pelvis": "pelvis", "Spine": "spine", "Spine1": "chest", "Neck": "neck", "Head": "head",
         "L_Clavicle": "clavicle.L", "L_UpperArm": "upper_arm.L", "L_Forearm": "lower_arm.L", "L_Hand": "hand.L",
         "R_Clavicle": "clavicle.R", "R_UpperArm": "upper_arm.R", "R_Forearm": "lower_arm.R", "R_Hand": "hand.R",
         "L_Thigh": "thigh.L", "L_Calf": "shin.L", "L_Foot": "foot.L", "R_Thigh": "thigh.R", "R_Calf": "shin.R",
         "R_Foot": "foot.R"}
for old, new in names.items():
    rig.data.bones["Bip001_" + old].name = new
scene = bpy.context.scene
scene.frame_start, scene.frame_end = 1, 409
scene.render.fps, scene.render.fps_base = 30, 1.0
# The camera fitted to the reference video, in the FBX's metres.
camera = bpy.data.objects.new("Camera", bpy.data.cameras.new("Camera"))
scene.collection.objects.link(camera)
camera.data.lens, camera.data.sensor_width, camera.data.sensor_fit = 53.443088, 36.0, "AUTO"
camera.data.shift_x, camera.data.shift_y = 0.001378, -0.000052
camera.data.clip_start, camera.data.clip_end = 0.01, 100.0
camera.location = Vector((0.000252, -308.133099, 192.032065)) * 0.01
camera.rotation_euler = Euler((1.274699, -0.000279, -0.136437), "XYZ")
scene.camera = camera
render = scene.render
render.resolution_x, render.resolution_y, render.resolution_percentage = 500, 500, 100
render.engine = "BLENDER_WORKBENCH"
scene.display.shading.light = "STUDIO"
scene.display.shading.color_type = "TEXTURE"
scene.world = scene.world or bpy.data.worlds.new("World")
scene.world.color = (0.105, 0.117, 0.147)
scene.view_settings.view_transform = "Standard"
render.film_transparent = False
render.image_settings.media_type = "IMAGE"
render.image_settings.file_format = "PNG"
render.image_settings.color_mode = "RGB"
bpy.ops.file.pack_all()
bpy.ops.wm.save_as_mainfile(filepath=blend)
render.filepath = os.path.join(frames, "f_")
bpy.ops.render.render(animation=True)
print("LIVE_OK", blend)
