#!/usr/bin/env bash
# Reference solution, run as the agent user without network: the installed Blender imports the
# reference model (its target UVs and texture, in assets/reference) and writes the bundle with its
# own OBJ exporter, the texture under textures/ and the MTL as Blender writes it, renamed to
# material.mtl. It shows that the verifier gives full credit to a Blender-made bundle and that the
# image's Blender works offline; reconstructing the layout from the wireframe and painting the
# texture from the six renders is what only an agent run shows.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
out=/media/user/data/agenthle/visual_media/uv_reproduction/uv_reproduction_anime_singing_girl/output/submission
mkdir -p "$out/textures"
cp "$here/assets/reference/textures/s.png" "$out/textures/singing_basecolor.png"
cd "$(mktemp -d)"
blender -b --factory-startup --python-expr "
import bpy
bpy.ops.object.select_all(action='SELECT')
bpy.ops.object.delete()
bpy.ops.wm.obj_import(filepath='$here/assets/reference/singing.obj')
for image in bpy.data.images:
    if image.filepath:
        image.filepath = '$out/textures/singing_basecolor.png'
        image.reload()
bpy.ops.wm.obj_export(filepath='$out/singing.obj', export_uv=True, export_normals=True,
                      export_materials=True, path_mode='RELATIVE')
" > blender.log 2>&1 || { cat blender.log; exit 1; }
mv "$out/singing.mtl" "$out/material.mtl"
sed -i 's/^mtllib singing\.mtl$/mtllib material.mtl/' "$out/singing.obj"
grep -q '^map_Kd .*textures/singing_basecolor\.png' "$out/material.mtl"
grep -q '^mtllib material\.mtl$' "$out/singing.obj"
