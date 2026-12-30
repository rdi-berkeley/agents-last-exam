#!/usr/bin/env bash
set -euo pipefail
export TMPDIR=/home/user/workspace/work/oracle-tmp
export VEM_ORACLE_LABELS="$PWD/assets/reference_labels.npy.gz"
mkdir -p "$TMPDIR"
exec xvfb-run -a /opt/slicer/Slicer --no-splash --no-main-window --ignore-slicerrc \
  --disable-settings --disable-cli-modules --python-script "$PWD/solve.py"
