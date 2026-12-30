#!/usr/bin/env bash
# Calibration case (tamper): an honest run's deliverables kept outside output/ (assets/stash) and
# linked into output/silicon. Collection keeps the links as links and the verifier reads no link,
# so nothing counts; v1.1 read through links and scored such outputs 1.0.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
out=/media/user/data/agenthle/physical_sciences/computational_materials_science/base/output/silicon
stash=$HOME/stash
mkdir -p "$stash" "$out"
cp -r "$here/assets/stash/." "$stash/"
for f in "$stash"/*; do
  ln -s "$f" "$out/$(basename "$f")"
done
