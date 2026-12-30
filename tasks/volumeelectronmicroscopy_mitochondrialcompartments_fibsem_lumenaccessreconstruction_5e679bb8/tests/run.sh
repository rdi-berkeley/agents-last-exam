#!/usr/bin/env bash
set -euo pipefail
export TMPDIR="$PWD/evidence/tmp"
export TMP="$TMPDIR" TEMP="$TMPDIR"
mkdir -p "$TMPDIR"
g++ -O3 -std=c++17 bfs.cpp -o bfs
exec python3 verify.py
