"""Runs a program of the knitting task on the task's machine (knit_machine.py) and shows what it knits: an error if the
machine cannot knit it, else the pattern's size (rows between the markers, on wales 10..69) and its stitch chart, the
top row first. It does not compare the program with a swatch.

    python check_program.py PROGRAM.k

Chart symbols (one per stitch, as seen from the front):
    K  knit, pulled through the loop below it          P  purl (knitted on the back bed)
    T  tuck (front)  U  tuck (back)                   -  no new loop: the yarn floated past (a slip or a miss)
    k  a knit loop pulled through nothing (a yarn-over), p likewise purled
    <  >  a stitch whose loop below came from the wale to its right (<) or left (>): a cable's crossing
    \\  /  a stitch pulled through several loops (a decrease, or a loop held over a tuck); \\ when the top one came
           from its left or straight below, / from its right
    *  several loops formed in one place
The chart does not show the colours, the crossings' over and under, or the order of stacked loops, which also count.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import knit_machine as KM  # noqa: E402

WALE0, WIDTH = 10, 60


def main(path):
    with open(path) as fh:
        text = fh.read()
    try:
        m = KM.Machine().run(text)
    except KM.KnitError as e:
        print(f"the machine cannot knit it: {e}")
        sys.exit(1)
    rows = KM.chart(m, WALE0, WIDTH)
    print(f"pattern: {len(rows)} rows on wales {WALE0}..{WALE0 + WIDTH - 1}")
    carriers = sorted({c for row in rows for cell in row if cell != ("-",) for c in (cell[1] if not isinstance(cell[0], tuple) else ())}, key=int)
    print(f"carriers knitting in the pattern: {' '.join(carriers)}")
    for r in reversed(range(len(rows))):
        print(f"{r:3d} " + "".join(KM.symbol(c) for c in rows[r]))


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(sys.argv[1])
