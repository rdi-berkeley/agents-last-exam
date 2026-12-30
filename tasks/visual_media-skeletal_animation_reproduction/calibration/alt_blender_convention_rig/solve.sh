#!/usr/bin/env bash
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
sub=/media/user/data/agenthle/visual_media/skeletal_animation_reproduction/skeletal_animation_reproduction_singing_anime_character/output/submission
mkdir -p "$sub"
cp "$here/assets/files$sub/final.blend" "$sub/final.blend"
frames=$(mktemp -d)
trap 'rm -rf "$frames"' EXIT
blender -b --factory-startup --disable-autoexec "$sub/final.blend" -noaudio --python-exit-code 1 --python-expr '
import bpy
scene = bpy.context.scene
scene.render.engine = "BLENDER_WORKBENCH"
scene.render.resolution_percentage = 100
scene.render.film_transparent = False
scene.render.use_compositing = scene.render.use_sequencer = scene.render.use_stamp = False
scene.render.image_settings.media_type = "IMAGE"
scene.render.image_settings.file_format = "PNG"
scene.render.image_settings.color_mode = "RGB"
scene.display.shading.light = "STUDIO"
scene.display.shading.color_type = "SINGLE"
scene.display.shading.single_color = (0.72, 0.72, 0.74)
scene.world = scene.world or bpy.data.worlds.new("World")
scene.world.color = (0.025, 0.08, 0.24)
scene.view_settings.view_transform = "Standard"
' -o "$frames/f_####" -s 1 -e 409 -j 1 -a
test -s "$frames/f_0409.png"
ffmpeg -v error -y -framerate 30 -start_number 1 -i "$frames/f_%04d.png" -c:v libx264 -pix_fmt yuv420p "$sub/preview.mp4"
