#!/usr/bin/env bash
set -euo pipefail
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 ITK_GLOBAL_DEFAULT_NUMBER_OF_THREADS=2
export VEM_ORACLE_LABELS="$PWD/assets/reference_labels.npy"
exec xvfb-run -a /opt/slicer/Slicer --no-splash --no-main-window --disable-settings --ignore-slicerrc --python-script "$PWD/export.py"
