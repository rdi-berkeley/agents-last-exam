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
printf '%s' "$REFERENCE_CASE" > "$here/prepare_reference.py"
printf '%s' "$REFERENCE_EXTRACT" > "$here/extract_results.py"
printf '%s' "$REFERENCE_REPORT" > "$here/generate_deliverables.py"
printf '%s' "$REFERENCE_PLOTS" > "$here/update_plots.py"
python "$here/prepare_reference.py" cx_profile_without_crown_top
