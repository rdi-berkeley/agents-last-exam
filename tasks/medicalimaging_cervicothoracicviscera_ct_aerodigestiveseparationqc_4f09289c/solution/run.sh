#!/usr/bin/env bash
set -euo pipefail
export QT_QPA_PLATFORM=xcb OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
export ITK_GLOBAL_DEFAULT_NUMBER_OF_THREADS=2
export ORACLE_ROOT="$PWD"
mkdir -p /home/user/work/oracle-tmp
export TMPDIR=/home/user/work/oracle-tmp
xvfb-run -a -s '-screen 0 1280x1024x24 -nolisten tcp' /opt/slicer/Slicer \
    --no-main-window --no-splash --disable-settings --ignore-slicerrc \
    --python-script "$PWD/build.py"
exec python3 "$PWD/reports.py"
