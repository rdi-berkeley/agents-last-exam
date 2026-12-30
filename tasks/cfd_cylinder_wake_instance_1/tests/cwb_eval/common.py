"""Shared helpers for the independent evaluator: safe loading, checks, scoring curves."""
from __future__ import annotations

import csv
import hashlib
import json
import math
import os
from pathlib import Path

MAX_FILE = 200 * 1024 * 1024


class Report:
    """Collects points, checks and notes per rubric item."""

    def __init__(self):
        self.items = []
        self.flags = []

    def add(self, item: str, points: float, max_points: float, detail: str = "", **data):
        points, max_points = float(points), float(max_points)
        if not math.isfinite(max_points) or max_points <= 0:
            raise ValueError(f"{item}: invalid maximum {max_points!r}")
        if not math.isfinite(points) or not 0 <= points <= max_points:
            raise ValueError(f"{item}: invalid points {points!r} for maximum {max_points!r}")
        self.items.append({"item": item, "points": points, "max": max_points,
                           "detail": detail, **data})
        return points

    def flag(self, code: str, detail: str):
        self.flags.append({"code": code, "detail": detail})

    def total(self, prefix: str = "") -> float:
        return sum(i["points"] for i in self.items if i["item"].startswith(prefix))

    def maximum(self, prefix: str = "") -> float:
        return sum(i["max"] for i in self.items if i["item"].startswith(prefix))


def inside(root: Path, p: Path) -> bool:
    try:
        Path(os.path.realpath(p)).relative_to(os.path.realpath(root))
        return True
    except ValueError:
        return False


def safe_file(root: Path, rel: str) -> Path | None:
    p = Path(root) / rel
    if not p.is_file() or p.is_symlink() or not inside(root, p):
        return None
    if p.stat().st_size > MAX_FILE or p.stat().st_size == 0:
        return None
    return p


def strict_json_loads(text):
    def reject_constant(constant):
        raise json.JSONDecodeError(f"non-JSON constant: {constant}", constant, 0)

    return json.loads(text, parse_constant=reject_constant)


def load_json(root: Path, rel: str):
    p = safe_file(root, rel)
    if p is None:
        return None
    try:
        value = strict_json_loads(p.read_text())
        return value if isinstance(value, dict) else None
    except (json.JSONDecodeError, UnicodeDecodeError, RecursionError):
        return None


def load_csv(root: Path, rel: str) -> list[dict] | None:
    p = safe_file(root, rel)
    if p is None:
        return None
    try:
        with open(p, newline="") as fh:
            return list(csv.DictReader(fh))
    except (csv.Error, UnicodeDecodeError):
        return None


def num(x) -> float | None:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def rel_err(a, b) -> float:
    if a is None or b is None:
        return math.inf
    return abs(a - b) / max(abs(b), 1e-300)


def ramp(err: float, full: float, zero: float) -> float:
    """1 for err <= full, 0 for err >= zero, linear in between."""
    if err is None or not math.isfinite(err):
        return 0.0
    if err <= full:
        return 1.0
    if err >= zero:
        return 0.0
    return (zero - err) / (zero - full)


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def get(d, *keys):
    for k in keys:
        if not isinstance(d, dict) or k not in d:
            return None
        d = d[k]
    return d
