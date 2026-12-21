#!/usr/bin/env bash
# Gmsh 4.8.4 from the distribution apt repositories.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive

if ! dpkg -s gmsh >/dev/null 2>&1; then
  apt-get update
  apt-get install -y --no-install-recommends gmsh
  rm -rf /var/lib/apt/lists/*
fi
ver="$( (gmsh --version 2>&1 || true) | head -n 1)"
case "$ver" in
  4.8.4*) ;;
  *) echo "[pkg gmsh-4.8.4] unexpected gmsh version '$ver'" >&2; exit 1 ;;
esac
echo "[pkg gmsh-4.8.4] OK ($ver)"
