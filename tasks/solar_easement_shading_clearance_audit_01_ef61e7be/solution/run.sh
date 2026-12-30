#!/usr/bin/env bash
set -euo pipefail
QT_QPA_PLATFORM=offscreen /usr/bin/python3 smoke.py
mkdir -p /home/user/output
cp assets/reconciled_solar_audit.gpkg /home/user/output/reconciled_solar_audit.gpkg
cp assets/zone_shading_audit.csv /home/user/output/zone_shading_audit.csv
