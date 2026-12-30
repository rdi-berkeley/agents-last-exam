"""Blender 5.0.1 script: render an OBJ's six views as v1.1 did, with one fixed material.

blender -b --factory-startup --python render_views.py -- --obj SCENE.obj --output-dir DIR

v1.1's blender_render_material_views.py (Workbench, studio light, texture colour, shadows at 0.2,
FXAA, 1024 x 1024, a 55 mm camera aimed at the bounding-box centre from 2.8 x its largest side)
with two changes: every material gets metallic 0, roughness 0.5 and specular 0.5 (what Blender
gives a default MTL), whatever the MTL said, and the background is transparent, so the alpha
channel is the object mask.
"""

import argparse
import json
import math
import sys
from pathlib import Path

import bpy
import mathutils

VIEW_SPECS = [
    ("front", 0.0, 18.0),
    ("back", 180.0, 18.0),
    ("left", 90.0, 18.0),
    ("right", 270.0, 18.0),
    ("top_front", 0.0, 45.0),
    ("bottom_front", 0.0, -18.0),
]
METALLIC, ROUGHNESS, SPECULAR = 0.0, 0.5, 0.5


def parse_args():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    parser = argparse.ArgumentParser()
    parser.add_argument("--obj", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--resolution", type=int, default=1024)
    return parser.parse_args(argv)


def fix_materials():
    for material in bpy.data.materials:
        material.metallic = METALLIC
        material.roughness = ROUGHNESS
        material.specular_intensity = SPECULAR
        if not material.use_nodes or material.node_tree is None:
            continue
        nodes = material.node_tree.nodes
        for node in nodes:
            if node.type == "BSDF_PRINCIPLED":
                node.inputs["Metallic"].default_value = METALLIC
                node.inputs["Roughness"].default_value = ROUGHNESS
                node.inputs["Specular IOR Level"].default_value = SPECULAR
        images = [node for node in nodes if node.type == "TEX_IMAGE"]
        if images:
            nodes.active = images[0]  # the texture Workbench draws


def main():
    args = parse_args()
    out_dir = Path(args.output_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete(use_global=False)
    bpy.ops.wm.obj_import(filepath=str(Path(args.obj).resolve()))
    objects = [obj for obj in bpy.context.scene.objects if obj.type == "MESH"]
    if not objects:
        raise RuntimeError("no mesh imported")
    fix_materials()

    points = [obj.matrix_world @ mathutils.Vector(corner) for obj in objects for corner in obj.bound_box]
    low = mathutils.Vector([min(p[i] for p in points) for i in range(3)])
    high = mathutils.Vector([max(p[i] for p in points) for i in range(3)])
    center, size = (low + high) * 0.5, high - low
    distance = max(size.x, size.y, size.z, 0.001) * 2.8

    scene = bpy.context.scene
    rig = bpy.data.objects.new("RenderRig", None)
    scene.collection.objects.link(rig)
    camera = bpy.data.objects.new("RenderCamera", bpy.data.cameras.new("RenderCameraData"))
    scene.collection.objects.link(camera)
    camera.parent = rig
    track = camera.constraints.new(type="TRACK_TO")
    track.target = rig
    track.track_axis = "TRACK_NEGATIVE_Z"
    track.up_axis = "UP_Y"
    scene.camera = camera
    camera.data.type = "PERSP"
    camera.data.lens = 55.0
    camera.data.clip_start = 0.01
    camera.data.clip_end = 10000.0

    scene.render.engine = "BLENDER_WORKBENCH"
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGBA"
    scene.render.resolution_x = scene.render.resolution_y = args.resolution
    scene.render.resolution_percentage = 100
    scene.render.film_transparent = True
    scene.display.render_aa = "FXAA"
    shading = scene.display.shading
    shading.light = "STUDIO"
    shading.background_type = "VIEWPORT"
    shading.background_color = (0.18, 0.19, 0.21)
    shading.color_type = "TEXTURE"
    shading.show_object_outline = False
    shading.show_cavity = False
    shading.show_shadows = True
    shading.shadow_intensity = 0.2

    manifest = []
    for name, azimuth, elevation in VIEW_SPECS:
        az, el = math.radians(azimuth), math.radians(elevation)
        rig.location = center
        camera.location = mathutils.Vector((
            math.sin(az) * distance * math.cos(el),
            -math.cos(az) * distance * math.cos(el),
            distance * math.sin(el),
        ))
        bpy.context.view_layer.update()
        scene.render.filepath = str(out_dir / f"{name}.png")
        bpy.ops.render.render(write_still=True)
        manifest.append({"name": name, "azimuth_deg": azimuth, "elevation_deg": elevation})
    (out_dir / "views.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")


main()
