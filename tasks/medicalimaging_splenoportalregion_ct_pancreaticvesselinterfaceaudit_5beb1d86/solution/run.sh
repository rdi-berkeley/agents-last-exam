#!/usr/bin/env bash
set -euo pipefail
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 ITK_GLOBAL_DEFAULT_NUMBER_OF_THREADS=2
export QTWEBENGINE_DISABLE_SANDBOX=1 LIBGL_ALWAYS_SOFTWARE=1
python3 prepare.py
xvfb-run -a /opt/slicer/Slicer --no-splash --no-main-window --disable-cli-modules --python-script "$PWD/build_native.py"
test -s /home/user/work/oracle-reopened.json
