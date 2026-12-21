#!/usr/bin/env bash
# OpenFOAM 1912 from the distribution apt repositories, binaries wrapped on PATH.
# Accepts the 1912.200626-1 builds (Debian bookworm -1+b1, Ubuntu 22.04 -1) and
# rejects the Ubuntu 24.04 -2build3 build, whose SHA1 digest stream is broken.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive

cand="$(apt-cache policy openfoam 2>/dev/null | awk '/Candidate:/{print $2; exit}')"
case "$cand" in
  1912.200626-1*) ;;
  *)
    apt-get update
    cand="$(apt-cache policy openfoam 2>/dev/null | awk '/Candidate:/{print $2; exit}')"
    case "$cand" in
      1912.200626-1*) ;;
      *) echo "[pkg openfoam-1912] refusing openfoam candidate '$cand' (need 1912.200626-1*)" >&2; exit 1 ;;
    esac
    ;;
esac

if ! dpkg -s openfoam libopenfoam >/dev/null 2>&1; then
  apt-get update
  apt-get install -y --no-install-recommends openfoam libopenfoam
  rm -rf /var/lib/apt/lists/*
fi

dpkg -L libopenfoam openfoam | grep -E '^/usr/bin/' | sort -u > /tmp/foam-bins.txt
test "$(wc -l < /tmp/foam-bins.txt)" -gt 100
while read -r bin; do
  [ -f "$bin" ] && [ -x "$bin" ] || continue
  printf '#!/bin/bash\nset +u\nsource /usr/share/openfoam/etc/bashrc\nexec %s "$@"\n' "$bin" \
    > "/usr/local/bin/$(basename "$bin")"
  chmod +x "/usr/local/bin/$(basename "$bin")"
done < /tmp/foam-bins.txt
rm -f /tmp/foam-bins.txt

timeout 120 /usr/local/bin/simpleFoam -help >/dev/null 2>&1
timeout 120 /usr/local/bin/pimpleFoam -help >/dev/null 2>&1
echo "[pkg openfoam-1912] OK ($cand)"
