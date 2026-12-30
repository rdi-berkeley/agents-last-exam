#!/usr/bin/env bash
set -euo pipefail
export MPLBACKEND=Agg OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
exec python3 verify.py
