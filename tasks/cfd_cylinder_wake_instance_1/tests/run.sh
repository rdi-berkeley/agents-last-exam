#!/usr/bin/env bash
set -euo pipefail
# Keep the inherited PYTHONPATH: _brew_stage.py provides the bundled ale_verify through it.
export PYTHONPATH="$PWD/trusted_src:$PWD${PYTHONPATH:+:$PYTHONPATH}"
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
export CWB_SANDBOX_USER=cwb-controller
export TMPDIR="$PWD/work/tmp"
mkdir -p "$TMPDIR"
chmod 755 "$PWD" "$PWD/work"
chmod 700 assets/private
exec /usr/bin/python3.12 verify.py
