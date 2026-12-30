#!/usr/bin/env bash
set -euo pipefail
export OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2 ITK_GLOBAL_DEFAULT_NUMBER_OF_THREADS=2
export VEM_ORACLE_DIR="$PWD"
mkdir -p /home/user/workspace/work/oracle-tmp
export TMPDIR=/home/user/workspace/work/oracle-tmp
export TMP="$TMPDIR" TEMP="$TMPDIR"
exec xvfb-run -a /opt/Slicer/Slicer --no-splash --no-main-window --disable-settings --ignore-slicerrc --python-script "$PWD/export.py"
