#!/usr/bin/env bash
set -euo pipefail
export NUM_CORES=8 OMP_NUM_THREADS=8 OPENBLAS_NUM_THREADS=1
exec python3 verify.py
