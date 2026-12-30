#!/usr/bin/env bash
set -euo pipefail
export QT_QPA_PLATFORM=offscreen
export OPENBLAS_NUM_THREADS=1
exec /usr/bin/python3 deliver.py
