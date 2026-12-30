#!/usr/bin/env bash
# Calibration case: put this case's final state in place (assets/files mirrors absolute paths:
# the handoff in output/ — config.mk, JOURNAL.md and the audit trail).
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
cd "$here/assets/files"
find . -mindepth 2 -type f -print0 | while IFS= read -r -d '' f; do
  dst="/${f#./}"; mkdir -p "$(dirname "$dst")"; cp "$f" "$dst"
done
