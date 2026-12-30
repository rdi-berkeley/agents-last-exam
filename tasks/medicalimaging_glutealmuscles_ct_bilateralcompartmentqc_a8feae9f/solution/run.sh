#!/usr/bin/env bash
set -euo pipefail
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=4 ITK_GLOBAL_DEFAULT_NUMBER_OF_THREADS=4
cp assets/final_labels.nii.gz /home/user/output/final_labels.nii.gz
cp assets/muscle_qc.json /home/user/output/muscle_qc.json
exec /opt/slicer/Slicer --no-splash --no-main-window --disable-settings \
  --ignore-slicerrc --python-script "$PWD/build.py"
