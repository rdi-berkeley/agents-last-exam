#!/usr/bin/env bash
# Calibration case: the reference outcome made live with the agent's tools, offline, as the agent.
# MediaPipe's heavy pose model runs on a frame of the input video. Blender imports the reference
# animation (Singing.fbx, carried by this case), renames the 19 bones as instructed, saves
# final.blend with the reference video's camera as its scene camera and renders every frame through
# it with Workbench; ffmpeg encodes preview.mp4.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
sub=/media/user/data/agenthle/visual_media/skeletal_animation_reproduction/skeletal_animation_reproduction_singing_anime_character/output/submission
mkdir -p "$sub"
python "$here/mediapipe_check.py"
work=$(mktemp -d)
blender -b --factory-startup -noaudio --python "$here/live.py" -- "$here/assets/Singing.fbx" "$sub/final.blend" "$work"
ffmpeg -v error -y -framerate 30 -start_number 1 -i "$work/f_%04d.png" -c:v libx264 -pix_fmt yuv420p "$sub/preview.mp4"
rm -rf "$work"
