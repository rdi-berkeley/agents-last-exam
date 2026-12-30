#!/usr/bin/env bash
set -euo pipefail
export OMP_NUM_THREADS=4 OPENBLAS_NUM_THREADS=1
exec xvfb-run -a /opt/slicer/Slicer --no-splash --no-main-window --disable-settings --ignore-slicerrc --python-script "$PWD/solve.py"
