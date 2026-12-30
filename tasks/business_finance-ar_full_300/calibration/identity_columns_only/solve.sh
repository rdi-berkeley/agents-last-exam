#!/usr/bin/env bash
# Calibration case: put this case's final state in place from assets/case.json: each download is a
# copy of an archive file (or a stub, or a symbolic link), and the workbook is assets/<workbook>.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
python3 - "$here/assets" <<'PY'
import json, os, shutil, sys
from pathlib import Path
assets = Path(sys.argv[1])
base = Path("/media/user/data/agenthle/business_finance/ar_full_300/base")
case = json.loads((assets / "case.json").read_text(encoding="utf-8"))
out = base / "output"
downloads = out / "downloads"
downloads.mkdir(parents=True, exist_ok=True)
for name, src in case["files"].items():
    dst = downloads / name
    if src == "stub":
        dst.write_bytes(b"%PDF-1.4\n% placeholder\n%%EOF\n")
    elif src.startswith("link:"):
        os.symlink(base / "input" / "announcements" / src[5:], dst)
    else:
        shutil.copyfile(base / "input" / "announcements" / src, dst)
if case.get("workbook"):
    shutil.copyfile(assets / case["workbook"], out / "final_dataset.xlsx")
PY
