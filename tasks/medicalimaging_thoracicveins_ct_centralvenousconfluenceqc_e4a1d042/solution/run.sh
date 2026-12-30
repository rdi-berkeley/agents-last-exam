#!/usr/bin/env bash
set -euo pipefail
cp assets/final_labels.nii.gz assets/venous_qc.json /home/user/output/
exec xvfb-run -a Slicer --no-splash --no-main-window --disable-settings --ignore-slicerrc --python-script "$PWD/build.py"
