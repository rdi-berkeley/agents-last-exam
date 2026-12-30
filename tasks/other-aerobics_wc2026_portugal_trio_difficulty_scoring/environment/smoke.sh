#!/usr/bin/env bash
# Build-time smoke test, run as the agent account (see the Dockerfile).
set -euo pipefail
video="$1/input/trio.mov"
pdf="$1/input/FIG Aerobic Gymnastics Code of Points (2025-2028).pdf"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
ffmpeg -version > "$work/version" && head -1 "$work/version"
ffprobe -v error -select_streams v:0 -show_entries stream=codec_name,width,height:stream_tags=rotate \
    -show_entries format=duration -of compact "$video"
ffmpeg -v error -ss 28 -i "$video" -frames:v 1 "$work/frame.png"
identify "$work/frame.png"
pdftotext "$pdf" "$work/cop.txt"
grep -Eq 'A ?309' "$work/cop.txt"
python - "$work/frame.png" "$pdf" <<'PY'
import sys
import cv2, fitz, numpy, openpyxl, pandas
from PIL import Image

frame, pdf = sys.argv[1:]
width, height = Image.open(frame).size
# The recording is stored portrait with a 90-degree display rotation; the broadcast is landscape.
assert width > height, f"frame {width}x{height}: the display rotation was not applied"
assert cv2.imread(frame).shape[:2] == (height, width)
assert any("309" in page.get_text() for page in fitz.open(pdf))
print("frame", width, "x", height, "| cv2", cv2.__version__, "| PyMuPDF", fitz.VersionBind,
      "| openpyxl", openpyxl.__version__, "| pandas", pandas.__version__, "| numpy", numpy.__version__)
PY

# VLC and LibreOffice with a scratch HOME, so the agent's profiles stay as the image sets them.
export HOME="$work/home"
mkdir -p "$HOME"
vlc --version 2> /dev/null | head -1
timeout 60 cvlc --intf dummy --vout dummy --aout dummy --start-time 28 --run-time 2 \
    --play-and-exit "$video" 2> "$work/vlc.log" || { cat "$work/vlc.log"; exit 1; }
soffice --version
printf 'FIG_code,credited_value\nA 309,0.9\n' > "$work/table.csv"
timeout 120 soffice --headless --calc --convert-to xlsx --outdir "$work" "$work/table.csv" > /dev/null
python - "$work/table.xlsx" <<'PY'
import sys
from openpyxl import load_workbook

rows = list(load_workbook(sys.argv[1]).worksheets[0].iter_rows(values_only=True))
assert rows == [("FIG_code", "credited_value"), ("A 309", 0.9)], rows
print("LibreOffice wrote", rows)
PY
