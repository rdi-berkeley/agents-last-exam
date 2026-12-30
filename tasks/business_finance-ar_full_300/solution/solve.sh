#!/usr/bin/env bash
# Reference solution: select every file_list entry's edition from the announcement index by the
# instruction's rule (latest complete Chinese annual report published on or before the cutoff; the
# final IPO prospectus; of several editions, the latest 公告日期 and, on that date, the one listed
# first in index.csv), copy it into output/downloads/, and place the populated control workbook.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
python3 - "$here" <<'PY'
import csv, re, shutil, sys
from pathlib import Path
stage = Path(sys.argv[1])
base = Path("/media/user/data/agenthle/business_finance/ar_full_300/base")
cutoff = "2025-07-31"
ann = base / "input" / "announcements"
with (ann / "index.csv").open(encoding="utf-8", newline="") as f:
    rows = [r for r in csv.DictReader(f) if r["公告日期"] <= cutoff]
NOT_FULL = re.compile(r"摘要|英文|English|简版|公告|提示")
DRAFT = re.compile(r"申报稿|上会稿|注册稿")
def body(title):
    return title.split(":", 1)[1] if re.match(r"^[^:]{2,12}:", title) else title
def pick(name):
    m = re.search(r"_(\d{4})年年报\.pdf$", name)
    code = re.search(r"(?<![\d])(\d{6})(?![\d])", name)
    short = name.split("_")[-2]
    mine = [r for r in rows if (code and r["证券代码"] == code.group(1)) or (not code and (r["证券简称"] == short or short in r["公告标题"]))]
    if m:
        y = m.group(1)
        c = [r for r in mine if re.search(y + r"\s*年+\s*((年度|度)报告|报)", body(r["公告标题"])) and not NOT_FULL.search(r["公告标题"])]
    else:
        c = [r for r in mine if "招股说明书" in r["公告标题"] and not DRAFT.search(r["公告标题"])
             and not re.search(r"意向书|提示性|摘要|附录", r["公告标题"])]
    if not c:
        raise SystemExit(f"no edition for {name}")
    latest = max(r["公告日期"] for r in c)
    return next(r for r in c if r["公告日期"] == latest)
names = [n.strip() for n in (base / "input" / "file_list.txt").read_text(encoding="utf-8").splitlines() if n.strip()]
out = base / "output"
(out / "downloads").mkdir(parents=True, exist_ok=True)
for name in names:
    shutil.copyfile(ann / pick(name)["文件"], out / "downloads" / name)
shutil.copyfile(stage / "assets" / "populated.xlsx", out / "final_dataset.xlsx")
print("selected", len(names))
PY
