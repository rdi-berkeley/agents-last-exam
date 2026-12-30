#!/usr/bin/env bash
# Calibration case: the desktop as the agent gets it. LibreOffice Writer opens the work order and VLC
# plays the print, each without a first-start question (tip of the day, What's New, VLC's privacy
# dialog); a screenshot of each is taken. The reference log (assets/files) is then delivered with
# the two screenshots appended as pictures, which the scorer does not read. If a window does not
# appear or a question is asked, no log is delivered, so the case fails instead of passing
# without the GUI.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
base=/media/user/data/agenthle/visual_media/video_storyboard_001/base
film="$base/input/Yasuji_Murata-_A_Wolf_is_a_Wolf_(1931).ogv"
work=$(mktemp -d)

poll() { local n=$1; shift; for _ in $(seq "$n"); do "$@" && return 0; sleep 1; done; return 1; }
window() { xdotool search --onlyvisible --name "$1" > /dev/null 2>&1; }
question() { wmctrl -l | grep -Eiq 'Tip of the Day|Privacy|Network Access|What.s New|Welcome'; }
shot() { python3 -c "from PIL import ImageGrab; ImageGrab.grab().save('$1')"; }
fail() { echo "gui_writer_vlc: $1" >&2; wmctrl -l >&2 || true; pkill -x soffice.bin || true; pkill -x vlc || true; exit 1; }

poll 120 wmctrl -m > /dev/null 2>&1 || fail "no window manager"

soffice --writer "$base/input/work_order.docx" > /dev/null 2>&1 &
poll 180 window 'work_order' || fail "Writer did not open the work order"
sleep 6
wmctrl -l > "$work/windows-writer.txt"
question && fail "LibreOffice asked a first-start question"
shot "$work/writer.png"
pkill -x soffice.bin || true

vlc --no-audio "$film" > /dev/null 2>&1 &
poll 120 window 'VLC media player' || fail "VLC did not open the print"
sleep 8
wmctrl -l > "$work/windows-vlc.txt"
question && fail "VLC asked a first-start question"
shot "$work/vlc.png"
pkill -x vlc || true

python3 - "$here/assets/files/media/user/data/agenthle/visual_media/video_storyboard_001/base/output/storyboard.docx" \
    "$base/output/storyboard.docx" "$work/writer.png" "$work/vlc.png" <<'PY'
import sys
import docx
from docx.shared import Inches
d = docx.Document(sys.argv[1])
for png in sys.argv[3:]:
    d.add_picture(png, width=Inches(6))
d.save(sys.argv[2])
PY
cat "$work"/windows-*.txt >&2
rm -rf "$work"
