#!/usr/bin/env bash
set -euo pipefail
cp assets/reference/* /home/user/workspace/output/
exec xvfb-run -a /opt/slicer/Slicer --no-splash --no-main-window --disable-settings --ignore-slicerrc --python-script "$PWD/reopen.py"
