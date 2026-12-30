"""A V-bed knitting machine that runs knitout programs (the subset of the knitting task), and the stitch chart of what
it knits.

The machine has a front bed (f) and a back bed (b) of NEEDLES needles each, and the yarn carriers 1 to CARRIERS. At
racking R (an integer, |R| <= MAX_RACK) front needle n faces back needle n - R. The program's operations:

    in C / inhook C          bring carrier C into work            out C / outhook C   take it out of work
    releasehook C            (no effect here)                     rack R              set the racking
    knit D N CS              form a new loop of the carriers CS on needle N, pulled through the loops that N holds;
                             those loops leave the needle (knitted off); D is the direction, + or -
    tuck D N CS              form a new loop on N; the loops it holds stay
    miss D N CS              move the carriers CS past N without forming a loop
    xfer N N2                move every loop of N onto N2, the needle on the other bed that N faces; the moved loops
                             lie on top of those N2 holds
    drop N                   let the loops of N go
    ;PATTERN-START, ;PATTERN-END   comments that mark the pattern (written by the task's cast-on and bind-off helper)
Lines starting with ';' are comments; ';!knitout-2' must be the first line.

What counts is the fabric: every loop, the needle and the pass in which it was formed, and the loops it was pulled
through (its parents, bottom to top as they lay on the needle). A pass is a run of knit, tuck and miss operations of one
carrier set in one direction (a turn of the direction, another carrier set, or a step back against the direction starts
a new one); the passes that form loops are the fabric's courses. The stitch chart covers the courses between the two
markers and the needles WALE0 .. WALE0 + width - 1: each cell is the loop formed there (or none: a float), as its kind
(K front knit, P back knit, T front tuck, U back tuck, - none), its carriers and its parents, each as (course offset,
wale offset, the number of the course's moved loops it crosses over, the number it crosses under); of two moved loops
whose paths cross, the one that came to its new wale later lies over the other. A loop's wale is its needle's (a back
needle's is the front needle it faces at the racking): a transfer between facing needles keeps it, and a loop racked
to another wale moves there with its next transfer; a transfer within one wale (to the other bed and back, as for a
purl) is no move.

    python knit_machine.py PROGRAM.k [WALE0 WIDTH]     # runs it, prints the chart
"""

import re
import sys

NEEDLES = 200
CARRIERS = 6
MAX_RACK = 4
MAX_HELD = 4  # loops one needle may hold
MAX_OPS = 400_000


class KnitError(Exception):
    pass


class Machine:
    def __init__(self):
        self.held = {}  # (bed, index) -> [loop ids], bottom to top
        self.rack = 0
        self.carriers_in = set()
        self.loops = []  # dicts: id, bed, index, wale, kind, carriers, parents, course, moved_at, at_wale
        self.pass_key = None
        self.pass_last = None  # the last needle index of the current pass
        self.course = -1  # the index of the current loop-forming pass (counted from the start)
        self.pass_formed = False
        self.clock = 0  # counts operations (the time of transfers)
        self.pattern = [None, None]  # the courses at which the pattern starts and ends

    @staticmethod
    def needle(tok, line):
        m = re.fullmatch(r"([fb])(-?\d+)", tok)
        if not m:
            raise KnitError(f"line {line}: not a needle: {tok}")
        n = int(m[2])
        if not 0 <= n < NEEDLES:
            raise KnitError(f"line {line}: needle {tok} outside 0..{NEEDLES - 1}")
        return m[1], n

    def carriers(self, toks, line):
        if not toks:
            raise KnitError(f"line {line}: no carriers")
        cs = []
        for t in toks:
            if not re.fullmatch(r"\d+", t) or not 1 <= int(t) <= CARRIERS:
                raise KnitError(f"line {line}: not a carrier: {t}")
            if t not in self.carriers_in:
                raise KnitError(f"line {line}: carrier {t} is not in work")
            cs.append(t)
        if len(set(cs)) != len(cs):
            raise KnitError(f"line {line}: a carrier twice")
        return tuple(sorted(cs, key=int))

    def wale(self, bed, index):
        return index if bed == "f" else index + self.rack

    def start_pass(self, direction, cs, index):
        key = (direction, cs)
        back = self.pass_last is not None and (
            (index < self.pass_last) if direction == "+" else (index > self.pass_last)
        )
        if key != self.pass_key or back:
            self.pass_key = key
            self.pass_formed = False
        self.pass_last = index

    def form(self, kind, bed, index, cs):
        if not self.pass_formed:
            self.course += 1
            self.pass_formed = True
        key = (bed, index)
        on = self.held.get(key, [])
        loop = {
            "id": len(self.loops),
            "bed": bed,
            "index": index,
            "wale": self.wale(bed, index),
            "kind": ("K" if bed == "f" else "P")
            if kind == "knit"
            else ("T" if bed == "f" else "U"),
            "carriers": cs,
            "parents": list(on) if kind == "knit" else [],
            "course": self.course,
            "moved_at": None,  # when the loop last came to another wale (orders crossing moves)
            "at_wale": self.wale(bed, index),  # the wale the loop is at now
        }
        self.loops.append(loop)
        if kind == "knit":
            self.held[key] = [loop["id"]]
        else:
            if len(on) + 1 > MAX_HELD:
                raise KnitError(f"needle {bed}{index} would hold {len(on) + 1} loops")
            self.held[key] = on + [loop["id"]]

    def run(self, text):
        lines = text.split("\n")
        if not lines or lines[0].strip() != ";!knitout-2":
            raise KnitError("the first line must be ;!knitout-2")
        ops = 0
        for no, raw in enumerate(lines, 1):
            s = raw.strip()
            if not s:
                continue
            if s.startswith(";"):
                if s in (";PATTERN-START", ";PATTERN-END"):
                    which = 0 if s == ";PATTERN-START" else 1
                    if self.pattern[which] is not None or (which == 1 and self.pattern[0] is None):
                        raise KnitError(f"line {no}: misplaced {s}")
                    # the pattern's first course is the next loop-forming pass; its end, the last one so far
                    self.pattern[which] = self.course + 1 if which == 0 else self.course
                    if which == 0:
                        self.pass_key = None
                continue
            ops += 1
            if ops > MAX_OPS:
                raise KnitError(f"more than {MAX_OPS} operations")
            self.clock += 1
            toks = s.split(";")[0].split()
            op, args = toks[0], toks[1:]
            if op in ("in", "inhook"):
                for c in args:
                    if not re.fullmatch(r"\d+", c) or not 1 <= int(c) <= CARRIERS:
                        raise KnitError(f"line {no}: not a carrier: {c}")
                    if c in self.carriers_in:
                        raise KnitError(f"line {no}: carrier {c} is already in work")
                    self.carriers_in.add(c)
            elif op in ("out", "outhook"):
                for c in args:
                    if c not in self.carriers_in:
                        raise KnitError(f"line {no}: carrier {c} is not in work")
                    self.carriers_in.discard(c)
            elif op == "releasehook":
                for c in args:
                    if c not in self.carriers_in:
                        raise KnitError(f"line {no}: carrier {c} is not in work")
            elif op == "rack":
                if (
                    len(args) != 1
                    or not re.fullmatch(r"-?\d+", args[0])
                    or abs(int(args[0])) > MAX_RACK
                ):
                    raise KnitError(f"line {no}: racking must be an integer within +-{MAX_RACK}")
                self.rack = int(args[0])
            elif op in ("knit", "tuck", "miss"):
                if len(args) < 3 or args[0] not in ("+", "-"):
                    raise KnitError(f"line {no}: {op} D N CS")
                bed, index = self.needle(args[1], no)
                cs = self.carriers(args[2:], no)
                self.start_pass(args[0], cs, index)
                if op != "miss":
                    self.form(op, bed, index, cs)
            elif op == "xfer":
                if len(args) != 2:
                    raise KnitError(f"line {no}: xfer N N2")
                (b1, i1), (b2, i2) = self.needle(args[0], no), self.needle(args[1], no)
                if b1 == b2:
                    raise KnitError(f"line {no}: a transfer goes to the other bed")
                front, back = (i1, i2) if b1 == "f" else (i2, i1)
                if back != front - self.rack:
                    raise KnitError(
                        f"line {no}: at racking {self.rack} f{front} does not face b{back}"
                    )
                moving = self.held.pop((b1, i1), [])
                dest = self.held.get((b2, i2), [])
                if len(dest) + len(moving) > MAX_HELD:
                    raise KnitError(
                        f"line {no}: needle {b2}{i2} would hold {len(dest) + len(moving)} loops"
                    )
                # a transfer between facing needles keeps the wale at this racking; a loop racked to another wale
                # since it came to its needle has moved there now (a transfer within one wale is no move)
                to_wale = self.wale(b2, i2)
                for lid in moving:
                    if self.loops[lid]["at_wale"] != to_wale:
                        self.loops[lid]["moved_at"] = self.clock
                        self.loops[lid]["at_wale"] = to_wale
                if moving:
                    self.held[(b2, i2)] = dest + moving
            elif op == "drop":
                if len(args) != 1:
                    raise KnitError(f"line {no}: drop N")
                self.held.pop(self.needle(args[0], no), None)
            elif op in (
                "amiss",
                "pause",
                "stitch",
                "x-stitch-number",
                "x-speed-number",
                "x-presser-mode",
            ):
                continue
            else:
                raise KnitError(f"line {no}: unknown operation {op}")
        if self.pattern[0] is None or self.pattern[1] is None:
            raise KnitError("the program lacks ;PATTERN-START or ;PATTERN-END")
        return self


def chart(m, wale0, width):
    """The stitch chart of the pattern: rows of cells (kind, carriers, parents) over the wales wale0 .. wale0+width-1."""
    first, last = m.pattern
    loops = m.loops
    rows = []
    by_cell = {}
    for lp in loops:
        if first <= lp["course"] <= last and wale0 <= lp["wale"] < wale0 + width:
            by_cell.setdefault((lp["course"] - first, lp["wale"] - wale0), []).append(lp)
    # the moved parents of each course and how their paths cross
    for r in range(last - first + 1):
        course = first + r
        moved = []
        for w in range(width):
            for lp in by_cell.get((r, w), []):
                for pid in lp["parents"]:
                    p = loops[pid]
                    if p["wale"] != lp["wale"]:
                        moved.append((pid, p["wale"], lp["wale"], p["moved_at"] or 0))
        over = {pid: 0 for pid, *_ in moved}
        under = {pid: 0 for pid, *_ in moved}
        for i in range(len(moved)):
            for j in range(i + 1, len(moved)):
                a, b = moved[i], moved[j]
                if (a[1] - b[1]) * (a[2] - b[2]) < 0:
                    top, bot = (a, b) if a[3] > b[3] else (b, a)
                    over[top[0]] += 1
                    under[bot[0]] += 1
        row = []
        for w in range(width):
            cell = by_cell.get((r, w), [])
            if not cell:
                row.append(("-",))
                continue
            sig = []
            for lp in sorted(cell, key=lambda q: (q["kind"], q["id"])):
                parents = tuple(
                    (
                        loops[pid]["course"] - course,
                        loops[pid]["wale"] - lp["wale"],
                        over.get(pid, 0),
                        under.get(pid, 0),
                    )
                    for pid in lp["parents"]
                )
                sig.append((lp["kind"], lp["carriers"], parents))
            row.append(tuple(sig) if len(sig) > 1 else sig[0])
        rows.append(row)
    return rows


def compare(truth, got):
    """The share of the truth's cells that the other chart has the same (rows and wales counted from the pattern's
    start; missing rows count as wrong)."""
    total = sum(len(row) for row in truth)
    right = 0
    for r, row in enumerate(truth):
        for w, cell in enumerate(row):
            if r < len(got) and w < len(got[r]) and got[r][w] == cell:
                right += 1
    return right / total


def symbol(cell):
    """One character for a cell of a printed chart."""
    if cell == ("-",):
        return "-"
    if isinstance(cell[0], tuple):
        return "*"
    kind, _, parents = cell
    if kind in "TU" or not parents:
        return kind.lower() if parents == () and kind in "KP" else kind
    if len(parents) > 1:
        return "/" if parents[-1][1] > 0 else "\\"
    dw = parents[0][1]
    if dw == 0:
        return kind
    return ">" if dw < 0 else "<"


def main():
    with open(sys.argv[1]) as fh:
        text = fh.read()
    m = Machine().run(text)
    wale0, width = (int(sys.argv[2]), int(sys.argv[3])) if len(sys.argv) > 3 else (0, NEEDLES)
    rows = chart(m, wale0, width)
    for row in reversed(rows):
        print("".join(symbol(c) for c in row))


if __name__ == "__main__":
    main()
