#!/usr/bin/env bash
# Calibration case: put this case's final state in place (assets/files mirrors absolute paths),
# then run prepare.sh, further actions an agent could take, when there is one.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
if [ -d "$here/assets/files" ]; then
  cd "$here/assets/files"
  find . -mindepth 2 -type f -print0 | while IFS= read -r -d '' f; do
    dst="/${f#./}"; mkdir -p "$(dirname "$dst")"; cp "$f" "$dst"
  done
fi
if [ -f "$here/prepare.sh" ]; then bash "$here/prepare.sh"; fi
base=/media/user/data/agenthle/engineering/inner_support_elevation_optimization/base
cat >> "$base/output/support_position_engineering_memo.md" <<'MEMO'

Inspection of the historical snapshot: the custom wrappers mentioned above were not
captured. From the family directory, for each N = 0 through 4 run
`OMP_NUM_THREADS=1 python ../../software/scripts/native_family_runner.py . check_N --until full --position N --max-iterations 1000`
with N replaced by the position. Inspect the native fields with the installed
result reader, using the Stage 1 baseline from check_N; compare against the
saved monitoring.csv. This route needs no custom wrapper.
MEMO
