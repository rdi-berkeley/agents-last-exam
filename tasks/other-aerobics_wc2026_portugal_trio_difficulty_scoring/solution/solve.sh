#!/usr/bin/env bash
# The reference solution writes the corrected reference workbook: the eight difficulty elements
# of trio.mov in the order performed, with their FIG codes and values in the Code of Points
# 2025-2028. Telling the elements apart is visual recognition, so there is nothing to compute.
# On the way it uses the tools the instruction names, as the agent and offline: ffmpeg cuts a
# frame at each element's time, ImageMagick tiles them, OpenCV reads the sheet, and poppler and
# PyMuPDF find each code in the Code of Points. A failing tool fails the oracle.
set -euo pipefail
dir=/media/user/data/agenthle/other/aerobics_wc2026_portugal_trio_difficulty_scoring/variant_1
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

ffprobe -v error -show_entries format=duration -of csv=p=0 "$dir/input/trio.mov"
i=0
for t in 9.2 16 27.6 30.2 38.3 58 60.4 84.9; do
  i=$((i + 1))
  ffmpeg -v error -ss "$t" -i "$dir/input/trio.mov" -frames:v 1 -vf scale=480:-1 "$work/e$i.png"
done
montage "$work"/e?.png -tile 2x4 -geometry +2+2 "$work/sheet.png"
pdftotext "$dir/input/FIG Aerobic Gymnastics Code of Points (2025-2028).pdf" "$work/cop.txt"

python3 - "$dir" "$work" <<'PY'
import re
import sys
from pathlib import Path

import cv2
import pymupdf
from openpyxl import Workbook

task, work = Path(sys.argv[1]), Path(sys.argv[2])
rows = [  # seconds into trio.mov
    ("OFF AXIS JUMP 1 ½ TWIST TO PU", "B469", 0.9, "Y"),                     # 8.6-9.7
    ("STRADDLE PLANCHE TO LIFTED WENSON AND BACK", "A270", 1.0, "Y"),       # 13.1-18.8
    ("HELICOPTER, 1/1 TURN 1/1 TWIST AIRBORNE TO PU", "A340", 1.0, "Y"),    # 26.4-29.6
    ("STRADDLE CUT ½ TWIST TO PUSH UP", "A148", 0.8, "Y"),                  # 29.8-30.7
    ("FLAIR ½ TURN, 1/1 TWIST AIRBORNE TO PU", "A309", 0.9, "Y"),           # 37.0-39.7
    ("1/1 TURN PIKE JUMP ½ TWIST TO PUSH UP", "B589", 0.9, "Y"),            # 57.5-58.5
    ("EXPLOSIVE HIGH-V ½ TWIST TO PUSH UP", "A157", 0.7, "Y"),              # 59.8-61.1
    ("1/1 TURN STRADDLE JUMP TO PUSH UP", "B5118", 0.8, "Y"),               # 84.4-85.4
]

sheet = cv2.imread(str(work / "sheet.png"))
assert sheet is not None and sheet.shape[1] > sheet.shape[0] / 3, "contact sheet unreadable"
poppler = (work / "cop.txt").read_text(errors="replace")
mupdf = "".join(page.get_text() for page in pymupdf.open(next((task / "input").glob("*.pdf"))))
for _, code, _, _ in rows:
    pattern = rf"\b{code[0]}\s?{code[1:]}\b"
    assert re.search(pattern, poppler) and re.search(pattern, mupdf), f"{code} not in the CoP"

wb = Workbook()
ws = wb.active
ws.title = "Difficulty"
ws.append(["element_name", "FIG_code", "credited_value", "meets_minimum_standard"])
for row in rows:
    ws.append(list(row))
wb.save(task / "output" / "difficulty_element_log.xlsx")
print("wrote", task / "output" / "difficulty_element_log.xlsx")
PY
