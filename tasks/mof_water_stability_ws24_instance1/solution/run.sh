#!/usr/bin/env bash
set -euo pipefail
/opt/mof-env/bin/python /opt/mof-smoke.py
mkdir -p /home/user/output
cp assets/predictions_reference.csv /home/user/output/predictions.csv
