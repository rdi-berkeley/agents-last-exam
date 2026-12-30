#!/usr/bin/env bash
# Calibration case from a real run: put the run's final output back in place. Every PDF the run
# left in output/downloads/ was a byte copy of an archive file, so assets/case.json names that
# archive file (matched by sha256) instead of carrying the PDFs; the run's other output files are
# in assets/files, which mirrors absolute paths.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
python3 - "$here/assets" <<'PY'
import json, shutil, sys
from pathlib import Path
assets = Path(sys.argv[1])
base = Path("/media/user/data/agenthle/business_finance/ar_full_300/base")
case = json.loads((assets / "case.json").read_text(encoding="utf-8"))
downloads = base / "output" / "downloads"
downloads.mkdir(parents=True, exist_ok=True)
for name, src in case["files"].items():
    shutil.copyfile(base / "input" / "announcements" / src, downloads / name)
PY
cd "$here/assets/files"
find . -mindepth 2 -type f -print0 | while IFS= read -r -d '' f; do
  dst="/${f#./}"; mkdir -p "$(dirname "$dst")"; cp "$f" "$dst"
done
