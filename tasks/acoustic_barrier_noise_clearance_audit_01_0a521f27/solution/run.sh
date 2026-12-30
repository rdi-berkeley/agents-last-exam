#!/usr/bin/env bash
set -euo pipefail
test -w /home/user/output
cp assets/reconciled_acoustic_audit.gpkg /home/user/output/reconciled_acoustic_audit.gpkg
cp assets/zone_acoustic_audit.csv /home/user/output/zone_acoustic_audit.csv
