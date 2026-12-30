#!/usr/bin/env bash
# Reference solution, run as the agent: make_log.py checks the print with ffprobe and PyAV, writes
# the shot log with python-docx and checks that LibreOffice renders it.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
base=/media/user/data/agenthle/visual_media/video_storyboard_001/base
python3 "$here/make_log.py" "$base/input/Yasuji_Murata-_A_Wolf_is_a_Wolf_(1931).ogv" "$base/output/storyboard.docx"
