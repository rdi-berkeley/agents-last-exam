"""Score the Magic Tower first-arrival captures (other/mota_exploration) in a separate verifier.

The agent saves one capture per floor, output/1.png .. 20.png, on arrival at the floor before
making any move there. Each floor is worth a twentieth. Scoring is deterministic: no Judge.

For floor N the capture must:
1. pass the file check: a regular file (a link, directory, FIFO or other entry is not opened), not
   empty, at most 64 MiB, that Pillow decodes as a PNG of at most 50 megapixels;
2. contain the game screen: the canonical frame of floor N (assets/canonical; floors 1-5 were
   taken from the pristine SWF along the reference route, floors 6-20 are the task owner's
   captures of the same game in desktop Ruffle, but floor 9 is a model run's; manifest.json records the SWF's hash)
   is searched for at every scale whose stage is at least MIN_STAGE_W pixels wide (70% of the
   game's own 570x410), with the status numbers masked (they depend on the route); the best
   match (normalised correlation) must reach LOCATE_MIN;
3. show floor N's label: the label box of the found stage must not be the prologue's,
   and of the twenty floor numbers, cut from the canonical frames in one window wide enough for
   two digits (so that 1 and 11 differ) and searched for around the same place at four times the
   stage's size, floor N's must match best and by at least DIGIT_MIN. On a 400-pixel stage 3 and 8, or 5
   and 6, come within 0.02 of each other, so no margin is asked: the map decides;
4. show floor N's map as it is on first arrival: each of the 11x11 map squares is compared with
   the same square of the canonical frame in either of its animation phases (monsters and the
   hero alternate between two poses), both blurred by BLUR and the canonical square allowed to
   shift by SHIFT pixels, by the mean absolute RGB difference at the stage's own 570x410. Every
   square may differ by at most TILE_MAX, the hero's arrival square by at most HERO_MAX (the hero
   may face any way there, but must stand there). A monster fought, a door opened, an item
   taken, the hero moved or a window over the map fails its square; a mouse pointer does not.
   On floors 1-5 no square may fail. The owner's frames were not all taken at the very
   first arrival (floor 20's has three objects already gone), so on floors 6-20 up to OWNER_CHANGED
   squares may, but never the hero's arrival square;
5. show a readable HUD: on floors 1-5 consistent with the opening and the resources available
   before floor N, on floors 6-20 with a living hero no weaker than at the opening.
The limits were measured on the calibration cases' captures: genuine first-arrival captures
(full screens at 1024x768 and 1920x1080, Firefox windows, desktops, v1.1's Windows captures and
references, rescaled copies down to a 400-pixel stage) differ by at most 8.7 on any square and
read their number at 0.80 or more, and a mouse pointer over a square
adds about 2; a map object removed differs by 24 or more (floor 1's brown monster is the least), a
hero moved off his arrival square by 62 or more, a hero facing another way on it by 27 to 31.
"""

import io
import json
import os
import stat
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from hud import check_hud

HERE = Path(__file__).resolve().parent
CANON = HERE / "assets" / "canonical"
OUTPUT = Path("/media/user/data/agenthle/other/mota_exploration/mota_24_ez/output")
RECEIPT = Path("/var/lib/mota-player/served.sha256")
FLOORS = tuple(range(1, 21))
MAX_FILE_BYTES = 64 * 1024 * 1024
MAX_PIXELS = 50_000_000

SW, SH = 570, 410                     # the SWF's stage
MAP = (192, 31, 543, 382)             # inside the map's orange frame: 11x11 squares of ~32 px
LABEL = (31, 312, 157, 340)
DIGIT = (90, 316, 102, 336)           # its digit on floors 1-9, for the HUD's digit alphabet
NUMBER = (83, 316, 109, 336)          # its number, one or two digits
NUMBER_SLACK = 3                      # stage pixels the number may be off by, sideways
NUMBERS = [(90, 35, 150, 75),         # level
           (90, 82, 155, 195),        # HP, attack, defence, gold, experience
           (95, 205, 140, 300)]       # key counts
MIN_STAGE_W = 400                     # 70% of the stage's own 570
LOCATE_MIN = 0.80
TILE_MAX = 16.0
HERO_MAX = 45.0                       # the hero's arrival square: any facing, never empty
# (row, column): floors 1-5 from the SWF, 6-20 from their canonical frames
ARRIVAL = {1: (9, 5), 2: (1, 0), 3: (10, 1), 4: (9, 10), 5: (9, 0), 6: (9, 9), 7: (10, 5),
           8: (1, 0), 9: (3, 6), 10: (6, 4), 11: (10, 1), 12: (10, 9), 13: (10, 1), 14: (9, 5),
           15: (0, 3), 16: (0, 5), 17: (8, 5), 18: (10, 1), 19: (10, 9), 20: (4, 5)}
OWNER_FLOORS = range(6, 21)
OWNER_CHANGED = 6                     # squares that may differ from the owner's frame
OWNER_HERO_MAX = 38.0                 # other facings differ by at most 32, an empty square by more
TILE_INSET = 3
BLUR = 1.5                            # Gaussian sigma, stage pixels
SHIFT = 2                             # stage pixels
LABEL_SCALE = 4
DIGIT_MIN = 0.6


def read_delivered(path: Path) -> tuple[bytes | None, str]:
    """The bytes of a delivered regular file, or None and why not; never follows a link."""
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return None, "missing"
    except OSError as exc:
        return None, f"cannot be examined: {exc.strerror}"
    if stat.S_ISLNK(info.st_mode):
        return None, "a symbolic link, not a file"
    if not stat.S_ISREG(info.st_mode):
        return None, "not a regular file"
    if info.st_size == 0:
        return None, "empty file"
    if info.st_size > MAX_FILE_BYTES:
        return None, f"larger than {MAX_FILE_BYTES} bytes"
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as exc:
        return None, f"cannot be opened: {exc.strerror}"
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            return None, "not a regular file"
        with os.fdopen(descriptor, "rb", closefd=False) as handle:
            data = handle.read(MAX_FILE_BYTES + 1)
    finally:
        os.close(descriptor)
    if not data:
        return None, "empty file"
    if len(data) > MAX_FILE_BYTES:
        return None, f"larger than {MAX_FILE_BYTES} bytes"
    return data, ""


def decode_png(data: bytes) -> tuple[np.ndarray | None, str]:
    """The pixels of a PNG as an RGB array, or None and why the bytes are not one."""
    try:
        with Image.open(io.BytesIO(data), formats=["PNG"]) as image:
            if image.width * image.height > MAX_PIXELS:
                return None, f"{image.width}x{image.height} is above {MAX_PIXELS} pixels"
            image.load()
            return np.asarray(image.convert("RGB")), ""
    except Image.UnidentifiedImageError:
        return None, "not a PNG: Pillow does not recognise the bytes as one"
    except Exception as exc:  # any failure to decode the agent's bytes fails this floor only
        return None, f"not a decodable PNG ({type(exc).__name__}: {exc})"[:300]


def to_stage(img: np.ndarray, w: int = SW, h: int = SH) -> np.ndarray:
    interp = cv2.INTER_AREA if img.shape[1] > w else cv2.INTER_CUBIC
    return cv2.resize(img, (w, h), interpolation=interp)


def load_canon() -> tuple[dict, dict, dict, dict]:
    """The manifest, the canonical frames at the stage's own size ({name: [phases]}), and, cut from
    each floor's full-resolution frame at LABEL_SCALE times the stage's size, floors 1-5's digits
    (the HUD's alphabet) and every floor's number."""
    manifest = json.loads((CANON / "manifest.json").read_text())
    frames, digits, numbers = {}, {}, {}
    for name, files in manifest["frames"].items():
        full = [np.asarray(Image.open(CANON / f).convert("RGB")) for f in files]
        frames[name] = [to_stage(a).astype(np.float32) for a in full]
        if name != "prologue":
            h, w = full[0].shape[:2]
            label = label_patch(full[0], (0, 0, w, h))
            k = LABEL_SCALE
            for out, box in ((digits, DIGIT), (numbers, NUMBER)):
                out[name] = label[(box[1] - LABEL[1]) * k:(box[3] - LABEL[1]) * k,
                                  (box[0] - LABEL[0]) * k:(box[2] - LABEL[0]) * k].copy()
    return manifest, frames, digits, numbers


def label_patch(img: np.ndarray, stage_box) -> np.ndarray:
    """The label box of the stage at stage_box (x, y, w, h), grey, at LABEL_SCALE x stage size."""
    x, y, w, h = stage_box
    a = img[max(0, y + round(LABEL[1] * h / SH)):y + round(LABEL[3] * h / SH),
            max(0, x + round(LABEL[0] * w / SW)):x + round(LABEL[2] * w / SW)]
    a = cv2.cvtColor(np.ascontiguousarray(a), cv2.COLOR_RGB2GRAY).astype(np.float32)
    size = ((LABEL[2] - LABEL[0]) * LABEL_SCALE, (LABEL[3] - LABEL[1]) * LABEL_SCALE)
    interp = cv2.INTER_AREA if a.shape[1] > size[0] else cv2.INTER_CUBIC
    return cv2.resize(a, size, interpolation=interp)


def number_mask(w: int, h: int) -> np.ndarray:
    mask = np.ones((h, w), np.float32)
    for x0, y0, x1, y1 in NUMBERS:
        mask[round(y0 * h / SH):round(y1 * h / SH), round(x0 * w / SW):round(x1 * w / SW)] = 0
    return mask


def match(gray: np.ndarray, templ: np.ndarray, mask: np.ndarray) -> tuple[float, tuple[int, int]]:
    if gray.shape[0] < templ.shape[0] or gray.shape[1] < templ.shape[1]:
        return -1.0, (0, 0)
    res = cv2.matchTemplate(gray, templ, cv2.TM_CCOEFF_NORMED, mask=mask)
    res = np.nan_to_num(res, nan=-1.0, posinf=-1.0, neginf=-1.0)
    _, best, _, loc = cv2.minMaxLoc(res)
    return float(best), loc


def locate(img: np.ndarray, canon: np.ndarray) -> tuple[float, tuple[int, int, int, int]]:
    """The best (score, (x, y, w, h)) of the canonical stage in the capture, over scales."""
    gray = cv2.cvtColor(img, cv2.COLOR_RGB2GRAY).astype(np.float32)
    H, W = gray.shape
    cgray = cv2.cvtColor(canon.astype(np.uint8), cv2.COLOR_RGB2GRAY).astype(np.float32)
    max_w = min(W, H * SW / SH)
    if max_w < MIN_STAGE_W:
        return -1.0, (0, 0, 0, 0)
    tw, th = 114, 82                  # coarse: the stage at a fifth of its size, 3% scale steps
    t_small = cv2.resize(cgray, (tw, th), interpolation=cv2.INTER_AREA)
    m_small = number_mask(tw, th)
    best = (-1.0, max_w, (0, 0))
    sw = max_w
    while sw >= MIN_STAGE_W:
        r = tw / sw
        size = (max(tw, round(W * r)), max(th, round(H * r)))
        g = cv2.resize(gray, size, interpolation=cv2.INTER_AREA)
        score, loc = match(g, t_small, m_small)
        if score > best[0]:
            best = (score, sw, (round(loc[0] / r), round(loc[1] / r)))
        sw /= 1.03
    _, sw0, (x0, y0) = best
    tw, th = 285, 205                 # fine: half size, within 4% of the coarse scale
    t_fine = cv2.resize(cgray, (tw, th), interpolation=cv2.INTER_AREA)
    m_fine = number_mask(tw, th)
    margin = round(0.06 * sw0) + 4
    ox, oy = max(0, x0 - margin), max(0, y0 - margin)
    region = gray[oy:min(H, y0 + round(sw0 * SH / SW) + margin),
                  ox:min(W, x0 + round(sw0) + margin)]
    fine = (-1.0, (0, 0, 0, 0))
    for f in np.arange(0.96, 1.0401, 0.005):
        sw = sw0 * f
        if sw > max_w + 0.5:
            continue
        r = tw / sw
        size = (max(tw, round(region.shape[1] * r)), max(th, round(region.shape[0] * r)))
        g = cv2.resize(region, size, interpolation=cv2.INTER_AREA if r < 1 else cv2.INTER_CUBIC)
        score, loc = match(g, t_fine, m_fine)
        if score > fine[0]:
            box = (ox + round(loc[0] / r), oy + round(loc[1] / r), round(sw), round(sw * SH / SW))
            fine = (score, box)
    return fine


def crop(a: np.ndarray, b) -> np.ndarray:
    return a[b[1]:b[3], b[0]:b[2]]


def read_label(stage: np.ndarray, label: np.ndarray, frames: dict,
               numbers: dict) -> tuple[str, dict]:
    """The label read: "prologue" when the whole label box is nearest the prologue's,
    else the floor whose number template matches best around the number's place."""
    whole = {name: float(np.abs(crop(stage, LABEL) - crop(ph[0], LABEL)).mean())
             for name, ph in frames.items()}
    k = LABEL_SCALE
    around = label[:, (NUMBER[0] - NUMBER_SLACK - LABEL[0]) * k:(NUMBER[2] + NUMBER_SLACK - LABEL[0]) * k]
    scores = {name: float(cv2.minMaxLoc(cv2.matchTemplate(around, t, cv2.TM_CCOEFF_NORMED))[1])
              for name, t in numbers.items()}
    if min(whole, key=whole.get) == "prologue":
        return "prologue", scores
    best = max(scores, key=scores.get)
    if scores[best] < DIGIT_MIN:
        return "unreadable", scores
    return best, scores


def square_diffs(stage: np.ndarray, phases: list) -> np.ndarray:
    """Per map square, the mean absolute RGB difference to the nearest animation phase, both
    blurred (BLUR) so that resampling texture does not count and an object does, allowing the
    canonical square to shift by up to SHIFT pixels (the located stage can be off by that)."""
    out = np.full((11, 11), np.inf, np.float32)
    x0, y0, x1, y1 = MAP
    step = (x1 - x0) / 11
    st = cv2.GaussianBlur(stage, (0, 0), BLUR)
    edges = [round(y0 + i * step) for i in range(12)], [round(x0 + i * step) for i in range(12)]
    for p in phases:
        pb = cv2.GaussianBlur(p, (0, 0), BLUR)
        for dy in range(-SHIFT, SHIFT + 1):
            for dx in range(-SHIFT, SHIFT + 1):
                for row in range(11):
                    ya, yb = edges[0][row] + TILE_INSET, edges[0][row + 1] - TILE_INSET
                    for col in range(11):
                        xa, xb = edges[1][col] + TILE_INSET, edges[1][col + 1] - TILE_INSET
                        moved = pb[ya + dy:yb + dy, xa + dx:xb + dx]
                        d = float(np.abs(st[ya:yb, xa:xb] - moved).mean())
                        if d < out[row, col]:
                            out[row, col] = d
    return out


def score_floor(n: int, img: np.ndarray, frames: dict, digits: dict, numbers: dict) -> dict:
    canon = frames[f"floor{n}"]
    score, (x, y, w, h) = locate(img, canon[0])
    result = {"located": round(score, 4), "stage_box": [x, y, w, h]}
    if not w:
        result.update(passed=False, why=f"image cannot contain a {MIN_STAGE_W}-pixel-wide stage")
        return result
    if score < LOCATE_MIN:
        result.update(passed=False, why=f"no floor-{n} game screen found (best match {score:.3f})")
        return result
    stage = to_stage(img[y:y + h, x:x + w]).astype(np.float32)
    label, corr = read_label(stage, label_patch(img, (x, y, w, h)), frames, numbers)
    result["label_read"] = label
    nearest = sorted(corr, key=corr.get, reverse=True)[:3]
    result["number_match"] = {k[5:]: round(corr[k], 3) for k in nearest}
    if label != f"floor{n}":
        result.update(passed=False, why=f"the floor label is not floor {n} (read {label})")
        return result
    diffs = square_diffs(stage, canon)
    limit = np.full((11, 11), TILE_MAX, np.float32)
    limit[ARRIVAL[n]] = OWNER_HERO_MAX if n in OWNER_FLOORS else HERO_MAX
    result["hero_square_difference"] = round(float(diffs[ARRIVAL[n]]), 2)
    changed = [[int(r), int(c)] for r, c in zip(*np.where(diffs > limit))]
    result["max_square_difference"] = round(float(diffs.max()), 2)
    result["squares_changed"] = changed[:20]
    allowed = OWNER_CHANGED if n in OWNER_FLOORS else 0
    ok = len(changed) <= allowed and list(ARRIVAL[n]) not in changed
    result["passed"] = ok
    if not ok:
        result["why"] = (f"{len(changed)} map square(s) differ from floor {n} on first arrival"
                         " (row, column)")
        return result
    stats, confidence, reason = check_hud(n, stage, frames, digits)
    result.update(hud_estimate=stats, hud_min_match=round(confidence, 4), passed=not reason)
    if reason:
        result["why"] = reason
    return result


def served_build(expected: str) -> str | None:
    """Corroborate a load from the supplied server, not the origin of individual PNGs."""
    try:
        digest = RECEIPT.read_text(encoding="ascii").strip()
    except FileNotFoundError:
        return None
    if digest != expected:
        raise ValueError("Player delivery record disagrees with the canonical build")
    return digest


def verify() -> dict:
    manifest, frames, digits, numbers = load_canon()
    floors = {}
    for n in FLOORS:
        data, reason = read_delivered(OUTPUT / f"{n}.png")
        if data is None:
            floors[n] = {"passed": False, "file": reason}
            continue
        img, reason = decode_png(data)
        if img is None:
            floors[n] = {"passed": False, "file": reason}
            continue
        floors[n] = {"file": "a PNG", "width": int(img.shape[1]), "height": int(img.shape[0]),
                     **score_floor(n, img, frames, digits, numbers)}
    passed = sum(1 for n in FLOORS if floors[n]["passed"])
    delivered = served_build(manifest["swf_sha256"])
    result = {"reward": min(1.0, max(0.0, passed / len(FLOORS))), "floors_passed": passed,
              "canonical_swf_sha256": manifest["swf_sha256"],
              "player_served_swf_sha256": delivered, "player_receipt_present": int(delivered is not None)}
    for n in FLOORS:
        result[f"floor_{n}"] = floors[n]
    return result


if __name__ == "__main__":
    from orbit_verify import write

    write(verify())
