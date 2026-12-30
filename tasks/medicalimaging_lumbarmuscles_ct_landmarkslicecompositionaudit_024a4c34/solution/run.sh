#!/usr/bin/env bash
set -euo pipefail
export OMP_NUM_THREADS=4 OPENBLAS_NUM_THREADS=4 QTWEBENGINE_DISABLE_SANDBOX=1
python3 alternative.py
python3 reports.py
xvfb-run -a /opt/slicer/Slicer --no-splash --no-main-window --disable-settings --ignore-slicerrc --python-script "$PWD/build_native.py"
python3 multilayer.py
xvfb-run -a /opt/slicer/Slicer --no-splash --no-main-window --disable-settings --ignore-slicerrc --python-script "$PWD/reopen_native.py"
test -s /home/user/output/scene.mrb
test -s /home/user/output/final.seg.nrrd
