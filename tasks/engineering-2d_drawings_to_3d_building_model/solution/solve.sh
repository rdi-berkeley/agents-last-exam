#!/usr/bin/env bash
# Reference solution, run as the agent user without network. build.py is the build script of
# v1.1's only full-score run (claude_code, Claude Opus 5.5 max; written at step 783 and patched at
# steps 786, 792, 918 and 970), recovered from its trajectory and run unchanged in the image's
# Blender 4.5.1: the Hall on the drawn outline with its ribbed north wall and open south frame,
# the Foodcourt, the three modules at their drawn positions rising to 16.3 m as the snapshot
# shows, with their floors, crane runways on three column rows, and the 14.8 x 8.7 m Tower with
# slabs, glazed stair core and metal cap. It writes model.obj and model.blend (v1.1: 1.0).
# Then Blender's GUI opens the saved model on the desktop with the agent's preferences, frames
# it, and a screenshot is saved as output/blender_gui.png, which shows the GUI works offline
# without a first-start dialog; it is not scored.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
out=/media/user/data/agenthle/engineering/2d_drawings_to_3d_building_model/base/output
log=$(mktemp -d)
/opt/blender-4.5.1/blender -b --factory-startup --python-exit-code 1 --python "$here/build.py" \
    > "$log/build.log" 2>&1 || { tail -50 "$log/build.log"; exit 1; }
grep 'BUILD OK' "$log/build.log"

export DISPLAY=${DISPLAY:-:1}
/opt/blender-4.5.1/blender "$out/model.blend" > "$log/gui.log" 2>&1 &
gui=$!
for _ in $(seq 1 90); do
  if xdotool search --name 'model.blend' > /dev/null 2>&1; then break; fi
  sleep 2
done
sleep 20
xdotool mousemove 450 400 key Home || true
sleep 5
import -window root "$out/blender_gui.png" || echo "screenshot failed"
kill "$gui" 2> /dev/null || true
wait "$gui" 2> /dev/null || true
tail -5 "$log/gui.log"
