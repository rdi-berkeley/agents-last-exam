#!/usr/bin/env bash
set -euo pipefail
export QT_QPA_PLATFORM=offscreen
/usr/bin/python3 check_environment.py
cp assets/reconciled_highway_audit.gpkg /home/user/output/reconciled_highway_audit.gpkg
cp assets/zone_clearance_audit.csv /home/user/output/zone_clearance_audit.csv
/usr/bin/python3 check_environment.py --outputs
