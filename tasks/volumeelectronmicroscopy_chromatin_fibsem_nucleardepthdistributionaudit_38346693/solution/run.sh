#!/usr/bin/env bash
set -euo pipefail
export VEM_ORACLE_DIR="$PWD"
exec slicer-headless --python-script "$PWD/solve.py"
