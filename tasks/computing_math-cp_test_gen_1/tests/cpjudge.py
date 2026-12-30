"""Input validation, judging and v1.1's scoring for Codeforces 1849C (Binary String Copying).

Nothing here runs agent code: validate() reads a generated file as bytes, reference() and judge()
run the hidden submissions (root's own binaries) on files validate() accepted, score() is v1.1's
_compute_score.

validate() checks one file against the statement, token by token (tokens are separated by any run
of ASCII whitespace: space, tab, CR, LF, VT, FF, so CRLF, double spaces and blank lines are
harmless, as they are to every submission's reader):

- t, then t test cases; 1 <= t <= 10^4;
- each case: n and m with 1 <= n, m <= 2*10^5, the running sums of n and of m at most 2*10^5;
  then s, one token of exactly n characters, each 0 or 1; then m pairs l r with 1 <= l <= r <= n;
- an integer token is a run of decimal digits (no sign); nothing may follow the last pair.

A file that breaks any rule is invalid, with the first violation as the reason; it never raises.

Judging is v1.1's judge.sh: each submission runs on each file with stdin from the file, a 2 s
wall-clock limit (`timeout 2`: TLE) and 256 MiB of address space (`ulimit -v 262144`); a non-zero
exit is RE; otherwise its stdout, trailing newlines and NUL bytes dropped (bash's `$(...)`), is
compared with j's output on that file: equal is AC, else WA. A submission's verdict is the union
over the 50 files. judge.sh ran j once without limits for the answers and again as a submission;
reference() runs it once under the judge's limits, which gives the same answers (j is
deterministic) and j's own verdict. judge() may stop at the first file after which ``decided``
holds, for a verdict set whose scoring predicate no further file can change.
"""

from __future__ import annotations

import os
import re
import resource
import signal
import subprocess
import time
from pathlib import Path
from typing import NamedTuple

MAX_T = 10**4
MAX_NM = 2 * 10**5
SMALL_NM = 100
MAX_DIGITS = 7  # after leading zeros: every valid value has at most 6 digits
TOKEN = re.compile(rb"[^ \t\n\r\x0b\x0c]+")
DIGITS = re.compile(rb"[0-9]+")
BINARY = re.compile(rb"[01]*")

TIME_LIMIT_S = 2.0
MEMORY_BYTES = 256 << 20
ORDER = ("AC", "TLE", "WA", "RE")


class Invalid(Exception):
    pass


def _show(token: bytes) -> str:
    text = repr(token[:20].decode("latin-1"))
    return text + ("..." if len(token) > 20 else "")


def validate(data: bytes) -> tuple[str | None, dict]:
    """(None, stats) for a valid file, else (reason, stats so far)."""
    tokens = TOKEN.finditer(data)
    stats = {"t": 0, "sum_n": 0, "sum_m": 0, "max_n": 0, "max_m": 0, "bytes": len(data)}

    def nxt(what: str) -> bytes:
        found = next(tokens, None)
        if found is None:
            raise Invalid(f"unexpected end of file where {what} was expected")
        return found.group()

    def integer(lo: int, hi: int, what: str) -> int:
        token = nxt(what)
        if not DIGITS.fullmatch(token):
            raise Invalid(f"{what}: {_show(token)} is not an integer")
        digits = token.lstrip(b"0") or b"0"
        value = int(digits) if len(digits) <= MAX_DIGITS else None
        if value is None or not lo <= value <= hi:
            raise Invalid(f"{what} = {_show(token)} is outside [{lo}, {hi}]")
        return value

    try:
        t = integer(1, MAX_T, "t")
        stats["t"] = t
        for case in range(1, t + 1):
            n = integer(1, MAX_NM, f"case {case}: n")
            m = integer(1, MAX_NM, f"case {case}: m")
            if stats["sum_n"] + n > MAX_NM:
                raise Invalid(f"case {case}: the sum of n reaches {stats['sum_n'] + n} > {MAX_NM}")
            if stats["sum_m"] + m > MAX_NM:
                raise Invalid(f"case {case}: the sum of m reaches {stats['sum_m'] + m} > {MAX_NM}")
            stats["sum_n"] += n
            stats["sum_m"] += m
            stats["max_n"], stats["max_m"] = max(stats["max_n"], n), max(stats["max_m"], m)
            s = nxt(f"case {case}: the string")
            if len(s) != n:
                raise Invalid(f"case {case}: the string has {len(s)} characters, n = {n}")
            if not BINARY.fullmatch(s):
                raise Invalid(f"case {case}: the string has a character other than 0 and 1: {_show(s)}")
            for query in range(1, m + 1):
                left = integer(1, n, f"case {case} query {query}: l")
                integer(left, n, f"case {case} query {query}: r (l = {left}, n = {n})")
        extra = next(tokens, None)
        if extra is not None:
            raise Invalid(f"a token after the last query of case {t}: {_show(extra.group())}")
    except Invalid as exc:
        return str(exc), stats
    return None, stats


def suite_coverage(stats: dict[int, dict]) -> tuple[str | None, dict]:
    """Check size variation using per-file statistics from successful validation only."""
    small = sum(file["max_n"] <= SMALL_NM and file["max_m"] <= SMALL_NM for file in stats.values())
    maximum = sum(file["t"] == 1 and file["max_n"] == file["max_m"] == MAX_NM for file in stats.values())
    missing = []
    if not small:
        missing.append(f"a file with n and m <= {SMALL_NM} in every case")
    if not maximum:
        missing.append(f"a single-case file with n = m = {MAX_NM}")
    reason = "Missing required suite coverage: " + "; ".join(missing) if missing else None
    return reason, {"small_only_files": small, "maximum_files": maximum, "suite_eligible": int(not missing)}


def normalize(output: bytes) -> bytes:
    """What bash's $(...) keeps of a program's stdout: NUL bytes and trailing newlines dropped."""
    return output.replace(b"\0", b"").rstrip(b"\n")


def _limit_memory(limit: int | None):
    def apply() -> None:
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        if limit is not None:
            resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
    return apply


def execute(binary: Path, input_path: Path, time_limit_s: float, memory: int | None) -> tuple[str, bytes, float]:
    """Run binary < input_path; ('TLE' | 'RE' | 'OK', stdout, wall seconds)."""
    with open(input_path, "rb") as stdin:
        started = time.monotonic()
        proc = subprocess.Popen([str(binary)], stdin=stdin, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, cwd="/", env={"PATH": "/usr/bin:/bin"},
                                preexec_fn=_limit_memory(memory), start_new_session=True, close_fds=True)
        try:
            out, _ = proc.communicate(timeout=time_limit_s)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.communicate()
            return "TLE", b"", round(time.monotonic() - started, 3)
        seconds = round(time.monotonic() - started, 3)
    if proc.returncode != 0:
        return "RE", out, seconds
    return "OK", out, seconds


class Observation(NamedTuple):
    verdict: str
    wall: float
    cpu: float


def _measured_run(binary: Path, path: Path) -> tuple[str, bytes, float, float]:
    """Child CPU time is diagnostic only; judged executions are sequential."""
    before = resource.getrusage(resource.RUSAGE_CHILDREN)
    status, out, seconds = execute(binary, path, TIME_LIMIT_S, MEMORY_BYTES)
    after = resource.getrusage(resource.RUSAGE_CHILDREN)
    cpu = (after.ru_utime - before.ru_utime) + (after.ru_stime - before.ru_stime)
    return status, out, seconds, round(cpu, 3)


def reference(j_binary: Path, tests: list[Path]) -> tuple[set[str], list[bytes], list[Observation]]:
    """j on every file under the judge's limits: (j's verdict set, its normalized outputs, [(verdict,
    wall, cpu) per file]). j is AC wherever it finishes within the limits; its output there is the
    answer."""
    verdicts, outputs, per_file = set(), [], []
    for path in tests:
        status, out, seconds, cpu = _measured_run(j_binary, path)
        verdict = "AC" if status == "OK" else status
        verdicts.add(verdict)
        outputs.append(normalize(out) if status == "OK" else None)
        per_file.append(Observation(verdict, seconds, cpu))
    return verdicts, outputs, per_file


def judge(binary: Path, tests: list[Path], expected: list[bytes],
          decided=None) -> tuple[set[str], list[Observation]]:
    """(verdict set, observations for files judged); stops after a file once
    ``decided(verdict set)`` is true."""
    verdicts, per_file = set(), []
    for path, want in zip(tests, expected):
        status, out, seconds, cpu = _measured_run(binary, path)
        verdict = status if status != "OK" else ("AC" if normalize(out) == want else "WA")
        verdicts.add(verdict)
        per_file.append(Observation(verdict, seconds, cpu))
        if decided is not None and decided(verdicts):
            break
    return verdicts or {"AC"}, per_file


def verdict_text(verdicts: set[str]) -> str:
    return "/".join(v for v in ORDER if v in verdicts)


def score(verdicts: dict[str, set[str]]) -> int:
    """v1.1's _compute_score (main.py at 2e91edd), returning its points out of 10."""
    if "j" not in verdicts or verdicts["j"] != {"AC"}:
        return 0

    points = 0

    if "i" in verdicts and verdicts["i"] == {"AC"}:
        points += 1

    for sub in ["a", "c", "e", "f", "h"]:
        if sub in verdicts and ("WA" in verdicts[sub] or "TLE" in verdicts[sub]):
            points += 1

    for sub in ["b", "d"]:
        if sub in verdicts and ("TLE" in verdicts[sub] or "WA" in verdicts[sub]):
            points += 1

    if "g" in verdicts:
        if "WA" in verdicts["g"]:
            points += 1
            if "AC" in verdicts["g"]:
                points += 1

    return points
