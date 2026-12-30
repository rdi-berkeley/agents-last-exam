#!/usr/bin/env bash
set -euo pipefail
export ORACLE_STAGE="$PWD"
exec xvfb-run -a Slicer --no-splash --no-main-window --disable-settings --ignore-slicerrc --python-script "$PWD/build.py"
