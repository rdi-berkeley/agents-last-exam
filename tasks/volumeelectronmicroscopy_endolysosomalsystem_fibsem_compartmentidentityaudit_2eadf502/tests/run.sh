#!/usr/bin/env bash
set -euo pipefail
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=2 LIBGL_ALWAYS_SOFTWARE=1
exec python3 verify.py
