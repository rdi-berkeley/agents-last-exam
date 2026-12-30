"""The fixed start and end of every program of the knitting task: write your pattern's rows between them.

    import knit_helpers as H
    lines = H.header() + H.cast_on() + [your rows] + H.bind_off(carriers_used)

cast_on() brings carrier 1 in, casts on the swatch's 60 wales (front needles f10 to f69: tucks on alternate needles in
two passes, then two knitted rows) and writes the ;PATTERN-START marker; your first row follows, knitted from left
to right (direction +), the cast-on having ended on the left. bind_off(carriers) writes the ;PATTERN-END marker,
brings every loop to the front bed at racking 0, knits two rows of waste yarn (carrier 6) and drops the loops; pass it
every carrier your rows brought in, to take them out.
"""

WALE0, WIDTH = 10, 60
MAIN, WASTE = "1", "6"


def header():
    return [";!knitout-2", ";;Carriers: 1 2 3 4 5 6", ";;Position: Center"]


def cast_on():
    n = list(range(WALE0, WALE0 + WIDTH))
    out = [f"inhook {MAIN}"]
    out += [f"tuck + f{i} {MAIN}" for i in n if (i - WALE0) % 2 == 0]
    out += [f"tuck - f{i} {MAIN}" for i in reversed(n) if (i - WALE0) % 2 == 1]
    out += ["releasehook " + MAIN]
    out += [f"knit + f{i} {MAIN}" for i in n]
    out += [f"knit - f{i} {MAIN}" for i in reversed(n)]
    out += [";PATTERN-START"]
    return out


def bind_off(carriers):
    n = list(range(WALE0, WALE0 + WIDTH))
    out = [";PATTERN-END", "rack 0"]
    out += [f"xfer b{i} f{i}" for i in n]
    out += [f"inhook {WASTE}"]
    out += [f"knit + f{i} {WASTE}" for i in n]
    out += [f"knit - f{i} {WASTE}" for i in reversed(n)]
    out += [f"drop f{i}" for i in n]
    out += [f"outhook {c}" for c in sorted(set(carriers) | {WASTE}, key=int)]
    return out
