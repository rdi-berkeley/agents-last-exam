import hashlib
import os
import stat
from collections import Counter
from pathlib import Path

import knit_helpers
import knit_machine
from topology import chart

SWATCHES = ("panel1", "panel2", "panel3")
MAX_BYTES = 5_000_000
WALE0, WIDTH = 10, 60
TRUTH_SHA256 = {
    "panel1": "1338232abb7d6abad063c23e331732f8708127d5a957f7cc6ca7cc97e028e532",
    "panel2": "2509b2bde6478132815ffd2d844113b4155e16cc5ad6191b714a3959ccc88ac2",
    "panel3": "d129807578f84b4b15c1f2726de9096bf848c747211729574695b49379f4080b",
}


def normalized_lines(text):
    result = []
    for raw in text.splitlines():
        stripped = raw.strip()
        if not stripped:
            continue
        if stripped.startswith(";"):
            if stripped in (";!knitout-2", ";PATTERN-START", ";PATTERN-END") or stripped.startswith(
                (";;Carriers:", ";;Position:")
            ):
                result.append(" ".join(stripped.split()))
        else:
            result.append(" ".join(stripped.split(";", 1)[0].split()))
    return result


def check_edges(text):
    lines = normalized_lines(text)
    prefix = knit_helpers.header() + knit_helpers.cast_on()
    if lines[:len(prefix)] != prefix:
        raise knit_machine.KnitError("program must start with the mill's header and cast-on")
    if lines.count(";PATTERN-START") != 1 or lines.count(";PATTERN-END") != 1:
        raise knit_machine.KnitError("program needs exactly one pair of pattern markers")
    end = lines.index(";PATTERN-END")
    active = set()
    for line in lines[:end]:
        operation, *arguments = line.split()
        if operation in ("in", "inhook"):
            active.update(arguments)
        elif operation in ("out", "outhook"):
            active.difference_update(arguments)
    if any(not carrier.isascii() or not carrier.isdigit() or len(carrier) != 1 for carrier in active):
        raise knit_machine.KnitError("invalid carrier")
    suffix = knit_helpers.bind_off(active)
    if lines[end:] != suffix:
        raise knit_machine.KnitError("program must end with the mill's bind-off")


def read_program(path):
    try:
        metadata = path.lstat()
    except (FileNotFoundError, NotADirectoryError):
        return None, "missing file"
    if not stat.S_ISREG(metadata.st_mode):
        return None, "not a regular file"
    if metadata.st_size > MAX_BYTES:
        return None, "file exceeds 5,000,000 bytes"
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            return None, "not a regular file"
        raw = stream.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        return None, "file exceeds 5,000,000 bytes"
    return raw, None


def load_truths(directory):
    truths = {}
    for panel in SWATCHES:
        raw = (Path(directory) / f"{panel}.k").read_bytes()
        if hashlib.sha256(raw).hexdigest() != TRUTH_SHA256[panel]:
            raise RuntimeError(f"protected reference integrity failure: {panel}")
        machine = knit_machine.Machine().run(raw.decode("utf-8"))
        truths[panel] = knit_machine.chart(machine, WALE0, WIDTH)
    return truths


def score_accuracy(accuracy):
    return min(1.0, max(0.0, (accuracy - 0.95) / (0.99 - 0.95)))


def score_program(raw, truth, missing_reason=None):
    result = {"score": 0.0, "accuracy": 0.0, "reference_cells": len(truth) * WIDTH}
    if raw is None:
        return dict(result, reason=missing_reason or "missing or non-regular file")
    result.update(bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest())
    if len(raw) > MAX_BYTES:
        return dict(result, reason="file exceeds 5,000,000 bytes")
    try:
        text = raw.decode("utf-8")
        check_edges(text)
        machine = knit_machine.Machine().run(text)
        got, row_count = chart(machine, WALE0, WIDTH, row_limit=len(truth))
    except (UnicodeDecodeError, knit_machine.KnitError, ValueError, OverflowError) as error:
        return dict(result, reason=f"invalid program: {error}"[:300])
    outside_loops = sum(
        not WALE0 <= loop["wale"] < WALE0 + WIDTH
        for loop in machine.loops
    )
    first, last = machine.pattern
    cell_counts = Counter(
        (loop["course"] - first, loop["wale"] - WALE0)
        for loop in machine.loops
        if first <= loop["course"] <= last and WALE0 <= loop["wale"] < WALE0 + WIDTH
    )
    surplus_cell_loops = 0
    for (row, wale), count in cell_counts.items():
        expected = truth[row][wale] if row < len(truth) else ("-",)
        allowance = len(expected) if isinstance(expected[0], tuple) else 1
        surplus_cell_loops += max(0, count - allowance)
    extra_loops = outside_loops + surplus_cell_loops
    right = sum(
        actual == expected
        for expected_row, actual_row in zip(truth, got)
        for expected, actual in zip(expected_row, actual_row)
    )
    total = max(len(truth), row_count) * WIDTH + extra_loops
    accuracy = right / total
    return dict(
        result,
        score=score_accuracy(accuracy),
        accuracy=accuracy,
        rows=row_count,
        extra_loops=extra_loops,
        outside_loops=outside_loops,
        surplus_cell_loops=surplus_cell_loops,
        correct_cells=right,
        compared_cells=total,
        reason="full machine simulation and ordered loop-topology comparison",
    )


def evaluate(output, truth_directory):
    truths = load_truths(truth_directory)
    results = {}
    for panel in SWATCHES:
        if Path(output).is_symlink():
            raw, reason = None, "output directory is a symbolic link"
        else:
            raw, reason = read_program(Path(output) / f"{panel}.k")
        results[panel] = score_program(raw, truths[panel], reason)
    return results
