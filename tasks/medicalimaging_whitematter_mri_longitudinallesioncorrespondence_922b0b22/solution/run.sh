#!/usr/bin/env bash
set -euo pipefail
export ORACLE_STAGE_DIR="$PWD"
python3 "$PWD/export_labels.py"
exec xvfb-run -a -s '-screen 0 1280x1024x24' /opt/slicer/Slicer \
    --no-splash --no-main-window --disable-settings --ignore-slicerrc \
    --python-script "$PWD/build_scene.py"
