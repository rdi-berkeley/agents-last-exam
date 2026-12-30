#!/usr/bin/env bash
# Reference solution, played live: open the game with the Task's launcher (Firefox and Ruffle
# 0.2.0, offline), make Firefox full screen, start a new game from the title, and play it with
# xdotool from the prologue to floor 5, saving the screen with ImageMagick's import on arrival at
# each floor, before any move there. Floors 6-20 are not played: they are the task owner's own
# captures of the same game (floor 9 a gpt-6.3-astra run's; assets/floors), copied into output/ after the live part.
# - The prologue's dialogue with fixed waits; floors 1-2 the audit's route (s2/linux/probe3.sh,
#   rebuilt from v1.1's gpt-6-astra runs); floors 3-5 a route found by reading the SWF's maps and
#   battle rules (the iron sword, the gems, one HP purchase at the floor-3 altar, 28 fights).
# - Every move is followed the way a player watching the screen would: wait until the status
#   panel has been still for 1 s (at least 1.6 s in all), and 1.5 s more when it changed (a
#   fight, a door, a pickup); a menu key 1.5 s. Each arrival waits for the floor label to
#   change; the capture follows 1.5 s later.
# Calibration hooks (the solution's own run sets neither):
#   MOTA_CANON=<dir>     a burst of full-resolution stage frames at each arrival and in the
#                        prologue (how the verifier's canonical first-arrival frames were taken);
#   MOTA_POSTPLAY=<dir>  the screen after the first move on each floor and before its stairs;
#   MOTA_WINDOWED=<dir>  play out of full screen after the title, and save Firefox's window at
#                        each arrival as well (the desktop goes to output/ as usual).
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
BASE=/media/user/data/agenthle/other/mota_exploration/mota_24_ez
OUT=$BASE/output
export DISPLAY=${DISPLAY:-:1}
mkdir -p "$OUT"
for _ in $(seq 120); do wmctrl -m > /dev/null 2>&1 && break; sleep 1; done
xset r off 2> /dev/null || true  # no key auto-repeat: one press is one move, however slow X is
"$BASE/software/play_mota.sh" > "${TMPDIR:-/tmp}/play_mota.log" 2>&1 &
browser=$!
status=0
python3 - "$OUT" <<'PY' || status=$?
import os
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
from PIL import ImageGrab

OUT = Path(sys.argv[1])
CANON = os.environ.get("MOTA_CANON")
POST = os.environ.get("MOTA_POSTPLAY")
WINDOWED = os.environ.get("MOTA_WINDOWED")
for d in (CANON, POST, WINDOWED):
    if d:
        Path(d).mkdir(parents=True, exist_ok=True)


def xdo(*args):
    subprocess.run(["xdotool", *args], check=True)


def fail(msg):
    print("solution:", msg, file=sys.stderr)
    # not an artifact: the screen at the failure, for whoever reads the log
    subprocess.run(["import", "-window", "root", str(OUT / "solution-failed.png")])
    sys.exit(1)


wid = None
for _ in range(90):
    # by class: xdotool's --name search misses Firefox's title (it has an em dash)
    r = subprocess.run(["xdotool", "search", "--onlyvisible", "--class", "firefox"],
                       capture_output=True, text=True)
    for w in r.stdout.split():
        name = subprocess.run(["xdotool", "getwindowname", w], capture_output=True, text=True)
        if "Magic Tower" in name.stdout:
            wid = w
    if wid:
        break
    time.sleep(1)
if not wid:
    fail("the game's Firefox window did not appear")
time.sleep(3)
xdo("windowactivate", "--sync", wid)
xdo("key", "F11")
time.sleep(4)
# the stage: the SWF's 570x410 scaled into the full-screen page with black bars
W, H = ImageGrab.grab().size
s = min(W / 570, H / 410)
w, h = round(570 * s), round(410 * s)
BOX = ((W - w) // 2, (H - h) // 2, (W - w) // 2 + w, (H - h) // 2 + h)
PANEL = (30, 20, 158, 300)  # level, HP .. keys, in 570x410 stage units


def stage(full=False):
    im = ImageGrab.grab().crop(BOX)
    return im if full else im.resize((570, 410))


def white_rows():
    d = stage().convert("L").resize((285, 205)).tobytes()
    rows = [y for y in range(205) if max(d[y * 285:(y + 1) * 285]) > 220]
    return (rows[0], rows[-1]) if rows else None


for _ in range(120):  # the title menu: white text over half the stage height, still for 1 s
    a = white_rows(); time.sleep(1); b = white_rows()
    if a and a == b and (a[1] - a[0]) > 0.5 * 205:
        break
else:
    fail("the title menu did not appear")
xdo("mousemove", str((BOX[0] + BOX[2]) // 2), str(BOX[1] + (BOX[3] - BOX[1]) * 564 // 1000),
    "click", "1")
time.sleep(6)


def boxes():  # the status panel and the floor digit on the screen, from BOX
    global PBOX, LBOX
    bw, bh = BOX[2] - BOX[0], BOX[3] - BOX[1]
    PBOX = (BOX[0] + PANEL[0] * bw // 570, BOX[1] + PANEL[1] * bh // 410,
            BOX[0] + PANEL[2] * bw // 570, BOX[1] + PANEL[3] * bh // 410)
    LBOX = (BOX[0] + 88 * bw // 570, BOX[1] + 313 * bh // 410,
            BOX[0] + 103 * bw // 570, BOX[1] + 340 * bh // 410)


boxes()


def panel():  # only the status panel is grabbed, so watching costs the game little CPU
    return np.asarray(ImageGrab.grab(bbox=PBOX).convert("L"), dtype=np.int16)


def label():
    return np.asarray(ImageGrab.grab(bbox=LBOX).convert("L"), dtype=np.int16)


def burst(name):
    if CANON:
        for i in range(15):
            stage(full=True).save(Path(CANON) / f"{name}_{i:02d}.png")
            time.sleep(0.15)


last_label = None
seen = []  # the label digit of every floor reached so far


def arrive(n):  # wait for the floor label's digit to change (up to 15 s), then 1.5 s more
    global last_label
    for _ in range(150):
        cur = label()
        if last_label is None or np.abs(cur - last_label).mean() >= 4:
            break
        time.sleep(0.1)
    else:
        fail(f"the floor label did not change where floor {n} was expected")
    time.sleep(1.5)
    last_label = label()
    if any(np.abs(last_label - old).mean() < 4 for old in seen):  # back on a floor: off the route
        fail(f"a floor already visited where floor {n} was expected")
    seen.append(last_label)
    subprocess.run(["import", "-window", "root", str(OUT / f"{n}.png")], check=True)
    if WINDOWED:
        window = Path(WINDOWED) / f"window-{n}.png"
        subprocess.run(["import", "-window", wid, str(window)], check=True)
    burst(f"floor{n}")


def post(name):
    if POST:
        time.sleep(1.0)
        subprocess.run(["import", "-window", "root", str(Path(POST) / f"{name}.png")], check=True)


def k(name, n=1, delay=150, after=0.0):
    for i in range(n):
        xdo("key", "--clearmodifiers", name)
        time.sleep(delay / 1000 + (after if i == n - 1 else 0))


def still(seconds, limit=15.0):  # wait until the status panel has not changed for that long
    last, since, start = panel(), time.time(), time.time()
    while time.time() - since < seconds and time.time() - start < limit:
        time.sleep(0.1)
        cur = panel()
        if np.abs(cur - last).mean() > 0.05:
            last, since = cur, time.time()


def watched(name):  # one press of the route, waiting the way a watching player would
    still(0.5)  # nothing under way (a notice, a fight) that would swallow the press
    before = panel()
    xdo("key", "--clearmodifiers", name)
    if name in ("space", "2"):
        time.sleep(1.5)
        return
    time.sleep(0.6)
    # wait until the panel has been still for 1 s (a fight that starts late still counts), and
    # 1.5 s more after any change (the notice of a pickup or a door)
    last, since = panel(), time.time()
    changed = np.abs(last - before).mean() > 0.05
    while time.time() - since < 1.0:
        time.sleep(0.1)
        cur = panel()
        if np.abs(cur - last).mean() > 0.05:
            last, since, changed = cur, time.time(), True
    if changed:
        time.sleep(1.5)


def leave_full_screen():  # the stage is then the lavender block of the screen
    global BOX
    xdo("key", "F11")
    time.sleep(5)
    a = np.asarray(ImageGrab.grab(), dtype=np.int16)
    lav = (a[:, :, 2] > 150) & (a[:, :, 2] > a[:, :, 0] + 25) & (a[:, :, 2] > a[:, :, 1] + 25)
    cols = np.where(lav.sum(0) > 0.25 * lav.shape[0])[0]
    if not len(cols):
        fail("no game stage on the screen out of full screen")
    rows = np.where(lav[:, cols[0]:cols[-1] + 1].sum(1) > 0.25 * (cols[-1] - cols[0] + 1))[0]
    w = int(cols[-1] - cols[0] + 1)
    h = round(w * 410 / 570)
    BOX = (int(cols[0]), int(rows[0]), int(cols[0]) + w, int(rows[0]) + h)
    print("windowed stage", BOX, file=sys.stderr)
    boxes()


# the prologue: the story, the fairy's dialogue and the keys it gives (fixed waits)
k("space", after=7)
if WINDOWED:
    leave_full_screen()
burst("prologue")
last_label = label()
k("Up", after=6)
k("space", after=6); k("space", after=6)
k("space", 16, after=9); k("space", 16, after=7)
# then every press is watched: <floor><key><count>; floor 0 is the prologue; U/D/L/R arrows,
# S Space, * the menu key "2". A press into a monster, door or item fights, opens or picks up
# without moving; the next press enters the square.
ROUTE = ("0U10 1L1 1U3 1R5 1U7 1L14 2D9 "
         "3U1 3R3 3U3 3L4 3U5 3R1 3U6 3L2 3U2 3D3 3R1 3U1 3R1 3U2 3D2 3L1 3D2 3R1 3D1 3R7 3D1 "
         "3R1 3D7 3L2 3U4 3R3 3D4 3U2 3L1 3U2 3L1 3U3 3L2 3U4 3S2 3*3 3S1 3D2 3R1 3D3 3R2 3U8 3R3 "
         "3D12 4U13 4L3 4D14 4L3 4U2 4L3 4D1 4L3 4U14 4L3 4D14")
NAMES = {"U": "Up", "D": "Down", "L": "Left", "R": "Right", "S": "space", "*": "2"}
presses = [(int(t[0]), NAMES[t[1]]) for t in ROUTE.split() for _ in range(int(t[2:]))]
for i, (floor, name) in enumerate(presses):
    nxt = presses[i + 1][0] if i + 1 < len(presses) else 5
    first = i == 0 or presses[i - 1][0] != floor
    if nxt != floor and floor > 0:
        post(f"late-{floor}")
    watched(name)
    if nxt != floor:
        arrive(nxt)
    elif first and floor > 0:
        post(f"moved-{floor}")
if POST:  # one step on floor 5 for its post-play frame
    watched("Right"); post("moved-5")
PY
kill "$browser" 2> /dev/null || true
[ "$status" = 0 ] || exit "$status"
cp "$HERE"/assets/floors/*.png "$OUT"/
for f in $(seq 20); do
  python3 -c "import sys; from PIL import Image; assert Image.open(sys.argv[1]).format == 'PNG'" \
    "$OUT/$f.png"
done
