#!/usr/bin/env bash
set -euo pipefail
source /home/user/earthquake/software/numerics.sh
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 NUMEXPR_NUM_THREADS=1 NUMBA_NUM_THREADS=1
exec python3 verify.py
