#!/usr/bin/env bash
set -euo pipefail
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1
cp assets/reference/final_labels.nii.gz assets/reference/measurements.csv assets/reference/qc_report.json assets/reference/provenance.json /home/user/workspace/output/
export ORACLE_STAGE="$PWD"
exec xvfb-run -a Slicer --no-splash --no-main-window --disable-settings --ignore-slicerrc --python-script "$PWD/build.py"
