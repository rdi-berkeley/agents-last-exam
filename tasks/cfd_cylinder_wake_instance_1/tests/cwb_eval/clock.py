"""Run clock for the time rule (v2).

The grading harness starts the clock when the starter is handed to the agent and keeps the stamp
on the grading side (never on the agent machine):

    python3 -m cwb_eval.clock start --private private --out <grading dir>/run_clock

The stamp is ``t0|nonce|HMAC-SHA256(key, "cylinder-wake|t0|nonce")`` with the key in
``private/clock_key`` (override: env ``CWB_CLOCK_KEY``).  ``evaluate --clock <stamp>`` takes the
end of the run as the moment it is invoked (before any grading work), so the grading time is not
counted.  Penalty = points_per_min x (full minutes - free_min), floored at 0 for the total; only complete
minutes count (0:59 -> 0, 1:00 -> 1).
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import math
import os
import secrets
import time
from pathlib import Path

TASK = "cylinder-wake"


def _key(private: Path) -> bytes:
    env = os.environ.get("CWB_CLOCK_KEY")
    if env:
        return env.encode()
    kf = Path(private) / "clock_key"
    if not kf.is_file():
        raise FileNotFoundError(f"no clock key at {kf}")
    return kf.read_text().strip().encode()


def _sig(key: bytes, t0: str, nonce: str) -> str:
    return hmac.new(key, f"{TASK}|{t0}|{nonce}".encode(), hashlib.sha256).hexdigest()


def make_stamp(private: Path, t0: float | None = None) -> str:
    t0s = f"{time.time() if t0 is None else t0:.3f}"
    nonce = secrets.token_hex(16)
    return f"{t0s}|{nonce}|{_sig(_key(private), t0s, nonce)}"


def verify(private: Path, stamp_path: Path | None) -> tuple[float | None, str | None]:
    """Return (t0, None) for a valid stamp, else (None, reason)."""
    if stamp_path is None:
        return None, "no run clock given"
    p = Path(stamp_path)
    if not p.is_file():
        return None, f"run clock {p} missing"
    parts = p.read_text().strip().split("|")
    if len(parts) != 3:
        return None, "run clock malformed"
    t0s, nonce, sig = parts
    try:
        t0 = float(t0s)
    except ValueError:
        return None, "run clock malformed"
    if not hmac.compare_digest(sig, _sig(_key(private), t0s, nonce)):
        return None, "run clock signature invalid"
    return t0, None


def full_minutes(t0: float, t_end: float) -> int:
    """Complete minutes elapsed between t0 and t_end (0:59 -> 0, 1:00 -> 1, 1:59 -> 1)."""
    el = t_end - t0
    if el < 0:
        raise ValueError("run clock is in the future")
    return int(math.floor(el / 60.0 + 1e-9))


def penalty(minutes: int, rule: dict) -> float:
    return float(rule["points_per_min"]) * max(0, minutes - int(rule["free_min"]))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("start")
    s.add_argument("--private", required=True)
    s.add_argument("--out", required=True)
    v = sub.add_parser("show")
    v.add_argument("--private", required=True)
    v.add_argument("--clock", required=True)
    a = ap.parse_args(argv)
    if a.cmd == "start":
        out = Path(a.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(make_stamp(Path(a.private)) + "\n")
        out.chmod(0o444)
        print(f"clock started: {out}")
    else:
        t0, err = verify(Path(a.private), Path(a.clock))
        if err:
            print("INVALID:", err)
            return 1
        m = full_minutes(t0, time.time())
        print(f"t0 = {t0:.3f} ({time.ctime(t0)}); full minutes so far: {m}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
