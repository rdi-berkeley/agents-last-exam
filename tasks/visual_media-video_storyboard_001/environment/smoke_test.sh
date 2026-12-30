#!/usr/bin/env bash
# Build-time check, run as the agent account with a scratch HOME: ffmpeg/ffprobe decode the print
# by its timestamps, OpenCV, PyAV and imageio read its frames, PySceneDetect runs, VLC plays it
# without a window, python-docx writes a DOCX with Japanese text that LibreOffice 25.2.7.2
# converts to PDF in a CJK font, the work order opens, and the inputs share one modification time.
set -euo pipefail
base=$1
film="$base/input/Yasuji_Murata-_A_Wolf_is_a_Wolf_(1931).ogv"
order="$base/input/work_order.docx"
work=$(mktemp -d)
cd "$work"

decoders=$(ffmpeg -hide_banner -decoders 2>/dev/null)
grep -q ' theora ' <<<"$decoders"
test "$(ffprobe -v error -select_streams v:0 -show_entries stream=codec_name,width,height -of csv=p=0 "$film")" = 'theora,400,300'
dur=$(ffprobe -v error -show_entries format=duration -of csv=p=0 "$film")
python -c "import sys; assert 676 < float(sys.argv[1]) < 677, sys.argv[1]" "$dur"
ffmpeg -v error -ss 418 -i "$film" -frames:v 1 ladder.png
test -s ladder.png

python - "$film" "$order" <<'PY'
import sys
import av, cv2, docx, fitz, imageio, imageio.v3, imageio_ffmpeg, lxml, numpy, PIL, scenedetect
film, order = sys.argv[1], sys.argv[2]
# OpenCV's own FFmpeg reads every picture in order and seeks by time.
cap = cv2.VideoCapture(film)
n = 0
while cap.read()[0]:
    n += 1
assert n == 19797, n
cap = cv2.VideoCapture(film)
cap.set(cv2.CAP_PROP_POS_MSEC, 418_000)
ok, frame = cap.read()
assert ok and frame.shape == (300, 400, 3), frame.shape
# PyAV: every picture decodes; the print's 467 empty packets (repeated frames) are skipped, so
# 19,797 pictures span 676.1 s of presentation time.
with av.open(film) as c:
    s = c.streams.video[0]
    pts = [float(f.pts * s.time_base) for p in c.demux(s) if p.size for f in p.decode()]
assert len(pts) == 19797 and 676 < pts[-1] < 676.2, (len(pts), pts[-1])
# imageio-ffmpeg's own ffmpeg binary (7.1) reads frames.
frames = imageio_ffmpeg.read_frames(film)
meta = next(frames)
assert tuple(meta["size"]) == (400, 300) and len(next(frames)) == 400 * 300 * 3, meta
frames.close()
# python-docx writes a log with Japanese intertitle text; the work order opens.
d = docx.Document()
d.add_paragraph("S01 | 00:00–00:08 | 漫画 狼は狼だ (A Wolf is a Wolf)")
d.save("log.docx")
w = docx.Document(order)
assert w.paragraphs[0].text == "WORK ORDER" and w.tables[0].rows[1].cells[1].text.startswith("漫画")
print("python ok", sys.version.split()[0], av.__version__, cv2.__version__, numpy.__version__,
      PIL.__version__, fitz.VersionBind, imageio.__version__, imageio_ffmpeg.__version__,
      scenedetect.__version__, lxml.__version__)
PY

scenedetect version
scenedetect -i "$film" -o scenes time -s 10s -e 30s detect-content list-scenes -q >/dev/null
ls scenes/*.csv >/dev/null

vlcv=$(vlc --version 2>/dev/null)
grep -q '^VLC version 3\.0\.16 ' <<<"$vlcv"
timeout 60 cvlc --intf dummy --vout dummy --no-audio --play-and-exit --start-time 415 --stop-time 417 "$film" >/dev/null 2>&1

lov=$(soffice --version)
grep -q '^LibreOffice 25\.2\.7\.2 ' <<<"$lov"
command -v swriter >/dev/null && command -v libreoffice >/dev/null
soffice --headless --convert-to pdf --outdir out log.docx >/dev/null 2>&1
pdftext=$(pdftotext out/log.pdf -)
grep -q '狼は狼だ' <<<"$pdftext"
fonts=$(pdffonts out/log.pdf)
grep -qi 'cjk' <<<"$fonts"
jafonts=$(fc-list :lang=ja family)
grep -q 'Noto Sans CJK JP' <<<"$jafonts"
python -c "import locale; assert locale.getpreferredencoding() == 'UTF-8', locale.getpreferredencoding()"

test "$(find "$base" -newermt @1776470400 -o ! -newermt @1776470399 | wc -l)" = 0
cd / && rm -rf "$work"
echo smoke ok
