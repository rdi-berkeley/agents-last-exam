#!/usr/bin/env bash
set -euo pipefail
export VIF_ORACLE_STAGE="$PWD"
export TMPDIR=/home/user/workspace/work/oracle-temp
mkdir -p "$TMPDIR"
export TMP="$TMPDIR" TEMP="$TMPDIR"
exec xvfb-run -a /opt/slicer/Slicer --no-splash --no-main-window --disable-settings --ignore-slicerrc --python-script "$PWD/export.py"
