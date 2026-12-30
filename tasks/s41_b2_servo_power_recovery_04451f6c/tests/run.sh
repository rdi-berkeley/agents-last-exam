#!/usr/bin/env bash
set -euo pipefail
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MPLCONFIGDIR="${TMPDIR:-/tmp}/s41-matplotlib"
exec python3 verify.py
