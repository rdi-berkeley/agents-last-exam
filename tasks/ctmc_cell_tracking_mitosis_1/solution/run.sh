#!/usr/bin/env bash
set -euo pipefail
source /home/user/ctmc/env.sh
OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 python /home/user/ctmc/smoke.py
mkdir -p /home/user/output
cp assets/tracks/*.txt /home/user/output/
