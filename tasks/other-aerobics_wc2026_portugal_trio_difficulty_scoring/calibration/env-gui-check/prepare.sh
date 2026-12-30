#!/usr/bin/env bash
set -euo pipefail
# Environment check, run as the agent user on the desktop, offline: VLC opens trio.mov and
# LibreOffice Calc opens a workbook, each in its own window, and neither shows a first-start
# dialog; screenshots and the window list go to output/gui-check/. Only then is the reference
# workbook put in place, so the reward is 1 exactly when both applications start cleanly.
set +e
T=/media/user/data/agenthle/other/aerobics_wc2026_portugal_trio_difficulty_scoring/variant_1
out=$T/output
export DISPLAY=${DISPLAY:-:1}
mkdir -p "$out/gui-check"
id > "$out/gui-check/id.txt"
work=$(mktemp -d)
python - "$work/check.xlsx" <<'EOF'
import sys
from openpyxl import Workbook
wb = Workbook()
wb.active.append(["element_name", "FIG_code"])
wb.active.append(["gui check", "A 309"])
wb.save(sys.argv[1])
EOF
window() {  # wait up to $2 s for a visible window whose title matches $1
  for _ in $(seq 1 "$2"); do
    sleep 1
    xdotool search --onlyvisible --name "$1" > /dev/null 2>&1 && return 0
  done
  return 1
}
shot() { python -c "from PIL import ImageGrab; ImageGrab.grab().save('$1')"; }
windows() { xdotool search --onlyvisible --name '.' getwindowname %@ 2> /dev/null; }
DIALOGS='Privacy|Network Access|Tip of the Day|Welcome|What.s New|Error'
ok=0
vlc "$T/input/trio.mov" > "$work/vlc.log" 2>&1 &
pid=$!
if window 'VLC media player' 90; then
  sleep 10; shot "$out/gui-check/vlc.png"
  { echo "== vlc"; windows; } >> "$out/gui-check/windows.txt"
  windows | grep -qiE "$DIALOGS" || ok=$((ok + 1))
fi
kill "$pid" 2> /dev/null; sleep 2; kill -9 "$pid" 2> /dev/null
libreoffice --calc "$work/check.xlsx" > "$work/calc.log" 2>&1 &
pid=$!
if window 'check.xlsx' 180; then
  sleep 15; shot "$out/gui-check/calc.png"
  { echo "== calc"; windows; } >> "$out/gui-check/windows.txt"
  windows | grep -qiE "$DIALOGS" || ok=$((ok + 1))
fi
pkill -u "$(id -u)" -f soffice 2> /dev/null; kill "$pid" 2> /dev/null; sleep 2
pkill -9 -u "$(id -u)" -f soffice 2> /dev/null
tail -40 "$work/vlc.log" > "$out/gui-check/vlc.log"
tail -40 "$work/calc.log" > "$out/gui-check/calc.log"
if [ "$ok" = 2 ]; then
  cp /tmp/env-gui-check/difficulty_element_log.xlsx "$out/difficulty_element_log.xlsx"
else
  echo "$ok of the two applications opened a window without a first-start dialog" > "$out/gui-check/result.txt"
fi
rm -rf "$work" /tmp/env-gui-check
