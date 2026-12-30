#!/usr/bin/env bash
# Solve the task the way an agent would: a DPS-style (DDS) reconstruction with the staged
# checkpoint, run live from the inputs (dds_solve.py: default settings, one seed).
set -euo pipefail
base=/media/user/data/agenthle/health_medicine/limited_angle_ct_dps_reconstruction/base
here=$(cd "$(dirname "$0")" && pwd)
python "$here/dds_solve.py" "$base"
