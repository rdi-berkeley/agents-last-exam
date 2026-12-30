#!/usr/bin/env bash
set -euo pipefail
export QT_QPA_PLATFORM=offscreen
/usr/bin/python3 check_environment.py
cp assets/reconciled_fire_access_audit.gpkg /home/user/output/reconciled_fire_access_audit.gpkg
cp assets/zone_fire_access_audit.csv /home/user/output/zone_fire_access_audit.csv
