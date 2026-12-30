#!/usr/bin/env bash
set -euo pipefail
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=2 VTK_SMP_MAX_THREADS=4
exec python3 verify.py
