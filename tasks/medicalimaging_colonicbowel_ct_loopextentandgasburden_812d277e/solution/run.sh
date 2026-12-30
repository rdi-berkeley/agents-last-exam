#!/usr/bin/env bash
set -euo pipefail
cp assets/final_labels.nii.gz assets/measurements.csv assets/qc_report.json /home/user/output/
exec /opt/slicer/Slicer --no-splash --no-main-window --disable-cli-modules --python-script build.py
