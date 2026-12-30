#!/usr/bin/env bash
set -euo pipefail
export OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=1 LIBGL_ALWAYS_SOFTWARE=1
export TMPDIR=/home/user/workspace/work/oracle-temp
mkdir -p "$TMPDIR"
export TMP="$TMPDIR" TEMP="$TMPDIR"
exec xvfb-run -a /opt/slicer/Slicer --no-splash --no-main-window --ignore-slicerrc --python-script "$PWD/solve.py"
