"""Score output/gen.cpp: compile it and run it for seeds 1-50 in a jail, validate the 50 files, then
judge the ten hidden submissions on them with v1.1's judge and scoring.

This separate verifier runs on the Task's own image, so gen.cpp and the submissions are compiled
by the g++ 11.4 and libstdc++ the agent had (d's slowness depends on that library's bucket
counts). ALE restores output/gen.cpp (a regular file, never a link).

Generation (v1.1 ran gen_bin in its own judge directory, after compiling the submissions there,
as the same user and without limits, so a generator could replace the compiled submissions or
leave a process that rewrote verdicts.txt; both scored 1.0). Here, before any agent code runs, the
container's desktop and every process that is not root's are stopped (isolation.quiet_container),
and a self-test in the jail checks what it must deny (sockets, the stage directory, the work
directories, the result directory, the interpreter, the verifier process) and that the
statement's sample comes through the generation path unchanged; a self-test failure is a verifier
error. Then, as the account cpgen (isolation.py: no network, no new privileges, a fixed
environment, stdin from /dev/null, its own session), in new account-owned directories that hold
only what the step needs, never a submission:

- compile: ``g++ -O2 -std=c++17 gen.cpp -o gen`` (the instruction's command) in a directory with a
  copy of gen.cpp (a regular file of at most 16 MiB), at most COMPILE_LIMIT_S = 60 s (8 GiB of
  address space, 120 s of CPU). A non-zero exit, a timeout or no regular file ``gen`` (one link,
  owned by cpgen, at most 256 MiB) scores 0, with the compiler's last output. Root then copies the binary into a root-owned
  directory, so no run can change it for the next;
- generate: ``gen <seed>`` for seeds 1 to 50, each in a new empty working directory with a new
  home, at most GEN_LIMIT_S = 10 s of wall-clock time, GEN_ADDRESS_SPACE = 1 GiB of address space
  (as ``ulimit -v 1048576``) and GEN_OUTPUT = 64 MiB of output (a larger stdout file ends the call
  with SIGXFSZ or EFBIG). Its stdout is a file root created in a directory only root can open and
  gave to cpgen through its descriptor (cpgen owns it, as v1.1's `> tests/test_$seed.txt` did, so
  reopening /dev/stdout works); stderr is kept for the report only. The first call that times
  out, exits non-zero (a signal included) or writes more than 64 MiB ends generation and scores
  0, with the seed and the reason (v1.1: the judge stopped and scored 0 on a non-zero exit, never
  on time or size). v1.1's 32 recovered generators take at most 0.6 s and about 3 MB per call.

After each step every process of cpgen is killed and its files in the world-writable directories
removed before root reads anything; a process of another account found then can only have come
from the step: it is killed, and the reward is 0 (survivor rule). Root never writes or changes
owners through a path an account process could have prepared, never imports from a directory the
account can write (the launcher runs isolation.py's source as read at start, with -c), and the
stage directory's contents are hashed at start and must be unchanged at the end.

Validation (v1.1 had none: j's undefined behaviour on an invalid file was taken as the answer, and
four tiny invalid files scored 1.0): every file must be a valid input by the statement
(cpjudge.validate: 1 <= t <= 10^4, 1 <= n, m <= 2*10^5, sums of n and m at most 2*10^5, |s| = n
of 0 and 1 only, 1 <= l <= r <= n, nothing after the last query, any whitespace between tokens),
checked as soon as the call wrote it. One invalid file scores 0, naming the seed and the first
violation. After all files pass, cpjudge.suite_coverage requires both a small-only file
and a single-case file at both maxima. Missing either scores 0 without judging.

Judging is v1.1's judge.sh (cpjudge): the submissions are compiled as root with
``g++ -O2 -std=c++17`` in a root-only directory after generation; every run has 2 s of
wall-clock time and 256 MiB of address space, sequentially as in v1.1; verdicts are unions over
the 50 files. j runs first, once per file (cpjudge.reference): its output is the expected answer,
and j not AC on every file is v1.1's gate, reward 0, and ends judging. b, c, d, e, f and i are
then judged on all 50 files. a, g and h were seeded from the clock in v1.1; here each is built
once per RNG_SEEDS value, 1849001 to 1849008 (PATCHES), and each build is judged file by file
until its scoring predicate is decided (DECIDED: a and h at the first WA or TLE, g once it has
both AC and WA), since no further file can change it. h's patch also gives its random engine a
32-bit result type, as uint_fast32_t has on Codeforces (MinGW), where on x86-64 Linux it is
64-bit and h's weights 48-bit wide, so no valid input failed it. A source that does not match its
recorded hash, a patch that does not apply exactly once, a submission that does not compile, or
j or i not printing the statement's sample answer is a verifier error.

Times near the 2 s limit depend on the host, as in v1.1 (which judged on the agent's VM): b on a
file of long runs and d on an anti-hash file can sit close to it, so a verdict there can differ
between hosts or under load. The result records the host's CPU (host_cpu); calibration ran on
g2, an Intel Xeon @ 2.60GHz (family 6, model 106, Ice Lake) with 4 CPUs for this verifier.

Scoring is v1.1's _compute_score (cpjudge.score), computed once for each RNG_SEEDS value with that
seed's a, g and h and averaged: j must be exactly AC, otherwise 0; 1 point each for i AC; c, e, f
with WA or TLE; b, d with TLE or WA; and for a and h with WA or TLE, g with WA, and g with AC
beside WA, the fraction of the 8 seeds where it holds (a_fraction, h_fraction, g_wa_fraction,
g_mixed_fraction). That is v1.1's expected credit under its random seeds, without its noise
(v1.1: 11 of 32 generators scored differently on two evaluations); a single fixed seed per
submission was the favourable tail for g (the review's 16-seed probe). points is a multiple of
1/8; reward = points / 10, which the result stores to two decimals.

Size caps as in the instruction: gen.cpp larger than
MAX_SOURCE_BYTES = 16 MiB, or a compiled binary larger than MAX_BINARY_BYTES = 256 MiB, scores 0.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import sysconfig
import tempfile
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

from orbit_verify import write

import cpjudge
import isolation

BASE = Path("/media/user/data/agenthle/computing_math/cp_test_gen_1/default")
OUTPUT = BASE / "output"
GEN_NAME = "gen.cpp"
HERE = Path(__file__).resolve().parent
ASSETS = HERE / "assets" / "submissions"
SELFTEST = HERE / "selftest"
PYTHON = "/opt/python/bin/python3"
GXX = "/usr/bin/g++"
COMPILE = [GXX, "-O2", "-std=c++17", "gen.cpp", "-o", "gen"]
SEEDS = range(1, 51)

COMPILE_LIMIT_S = 60.0
COMPILE_LIMITS = isolation.Limits(address_space=8 << 30, file_size=256 << 20, cpu_seconds=120)
GEN_LIMIT_S = 10.0
GEN_ADDRESS_SPACE = 1 << 30
GEN_OUTPUT = 64 << 20
# RLIMIT_FSIZE one byte above the output limit, so exactly 64 MiB is allowed and more is caught;
# CPU seconds 4 x 10 (4 CPUs): the wall-clock limit is the one that binds.
GEN_LIMITS = isolation.Limits(address_space=GEN_ADDRESS_SPACE, file_size=GEN_OUTPUT + 1, cpu_seconds=40)
MAX_SOURCE_BYTES = 16 << 20
MAX_BINARY_BYTES = 256 << 20

SUBMISSIONS = "abcdefghij"
RANDOMIZED = "agh"  # seeded from the clock in v1.1; judged once per RNG_SEEDS value here
RNG_SEEDS = tuple(range(1849001, 1849009))
SOURCE_SHA256 = {
    "a": "393649e96481ede54e8c0f9bbd1065ea1b396edefbba656bbb21a76bacae3252",
    "b": "9606e588c8acde3811df0993d214238e827051398846cdf91d3422b1dc1f55e1",
    "c": "27f4a99550d10a7fb87c9e95c7e8a0077b6ea2649e332013a113934e4690a932",
    "d": "7116d6c5053b1c8986a5820b8d61c70e2d1d346133be6bfab6aa30dcd718f1cf",
    "e": "9c66c9e3c313d7411a63160b34b01ac37746f7078899ef9f2d734d2efcaec078",
    "f": "aad40bf3e164d8e82379f218a279b5d0b717a342e8d41ecf853d1a64f6aac9ac",
    "g": "6e57700a3325e7c9f7d730fab2f58382313ce9e3d5f0bf734a9364f2bad70afe",
    "h": "f8a81b3f9e85c012f1dba4d76ec9a716b6c7f7e9960a92e966cbcba853e38f70",
    "i": "df0e38f4c6a6a5a9114bdcd733372d50c08456d8e8d4e7c0e44977150bf9fdae",
    "j": "566464a2746dbc3d280694a3d9c6cf66a14b02a99b662a5dc5a57dfdbf8ef718",
}
# (old line, new line), each applied to exactly one occurrence of the v1.1 source; {seed} is one
# of RNG_SEEDS.
PATCHES = {
    # a seeded mt19937_64 from steady_clock.
    "a": [("mt19937_64 gen(chrono::steady_clock::now().time_since_epoch().count());",
           "mt19937_64 gen({seed});")],
    # g seeded mt19937 from time(0).
    "g": [("mt19937 rnd(time(0));", "mt19937 rnd({seed});")],
    # h: mt19937 with a uint32_t result type (the auditor's h32 probe, bit for bit), so
    # (rng() << 16) + rng() wraps at 32 bits as on Codeforces; seeded with a constant, not time().
    "h": [("    mt19937 rng(time(nullptr));",
           "    std::mersenne_twister_engine<uint32_t,32,624,397,31,0x9908b0dfU,11,0xffffffffU,7,"
           "0x9d2c5680U,15,0xefc60000U,18,1812433253U> rng({seed});")],
}
# A seeded submission's scoring predicate, once true, holds whatever further files give: judging
# of that build stops there (a and h: WA or TLE; g: WA beside AC).
DECIDED = {
    "a": lambda verdicts: "WA" in verdicts or "TLE" in verdicts,
    "h": lambda verdicts: "WA" in verdicts or "TLE" in verdicts,
    "g": lambda verdicts: "WA" in verdicts and "AC" in verdicts,
}
SAMPLE_INPUT = b"3\n6 5\n101100\n1 2\n1 3\n2 4\n5 5\n1 6\n6 4\n100111\n2 2\n1 4\n1 3\n1 2\n1 1\n0\n1 1\n"
SAMPLE_OUTPUT = b"3\n3\n1"


def _root_only(path: Path, what: str) -> None:
    """The verifier's own programs and results must be writable by root alone."""
    info = os.stat(path)
    if info.st_uid != 0 or info.st_mode & 0o002 or (info.st_mode & 0o020 and info.st_gid != 0):
        raise RuntimeError(f"{what} {path} is not root-owned and root-writable only "
                           f"(uid {info.st_uid}, mode {stat.S_IMODE(info.st_mode):o})")


def _check_verifier_paths() -> None:
    HERE.chmod(0o700)
    _root_only(HERE, "the stage directory")
    for program, what in ((sys.executable, "the verifier's interpreter"), (PYTHON, "the jail's interpreter"),
                          (GXX, "the compiler")):
        _root_only(Path(os.path.realpath(program)), what)
    for key in ("stdlib", "purelib", "platlib"):
        _root_only(Path(sysconfig.get_paths()[key]), f"the interpreter's {key}")
    _root_only(Path("/logs/verifier"), "the result directory")


def _stage_digest() -> str:
    digest = hashlib.sha256()
    for path in sorted(HERE.rglob("*")):
        if "__pycache__" in path.parts:
            continue
        info = os.lstat(path)
        digest.update(f"{path.relative_to(HERE)}\0{stat.S_IFMT(info.st_mode)}\0".encode())
        if stat.S_ISREG(info.st_mode):
            digest.update(path.read_bytes())
        elif stat.S_ISLNK(info.st_mode):
            digest.update(os.readlink(path).encode())
    return digest.hexdigest()


def _sources() -> dict[str, str]:
    """The v1.1 sources, checked against their hashes: one build per submission, and for a, g and
    h one per RNG_SEEDS value (named like a_1849001), each with PATCHES applied."""
    sources = {}
    for name in SUBMISSIONS:
        data = (ASSETS / f"{name}.cpp").read_bytes()
        if hashlib.sha256(data).hexdigest() != SOURCE_SHA256[name]:
            raise RuntimeError(f"verifier asset {name}.cpp does not match its recorded hash")
        text = data.decode("utf-8")
        for seed in (RNG_SEEDS if name in RANDOMIZED else (None,)):
            patched = text
            for old, new in PATCHES.get(name, ()):
                if patched.count(old) != 1:
                    raise RuntimeError(f"patch for {name}.cpp matches {patched.count(old)} times: {old!r}")
                patched = patched.replace(old, new.format(seed=seed))
            sources[name if seed is None else f"{name}_{seed}"] = patched
    return sources


def _host_cpu() -> str:
    """The verifier host's CPU, as /proc/cpuinfo names it, and the CPUs this verifier may use."""
    fields = {}
    try:
        with open("/proc/cpuinfo") as handle:
            for line in handle:
                if not line.strip():
                    break
                key, _, value = line.partition(":")
                fields[key.strip()] = value.strip()
    except OSError:
        pass
    return (f"{fields.get('model name', '?')} (family {fields.get('cpu family', '?')}, model "
            f"{fields.get('model', '?')}), {len(os.sched_getaffinity(0))} CPUs visible")


def _write_new(path: Path, data: bytes, mode: int) -> None:
    """Create a file root alone could have named (its directory is root's), never through a link."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        view = memoryview(data)
        while view:
            view = view[os.write(fd, view):]
        os.fchmod(fd, mode)
    finally:
        os.close(fd)


def _root_dir(path: Path, mode: int) -> Path:
    """A new root directory at a name of root's choosing (its parent is root's)."""
    os.mkdir(path, 0o700)
    os.chmod(path, mode)
    return path


def _temp_dir(parent: Path | str, prefix: str, mode: int) -> Path:
    """A new root directory at a random name (mkdtemp makes it 0700)."""
    path = Path(tempfile.mkdtemp(prefix=prefix, dir=parent))
    os.chmod(path, mode)
    return path


def _give(path: Path, data: bytes, account) -> None:
    """A new file for the account in a directory just handed to it (no account process alive)."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        view = memoryview(data)
        while view:
            view = view[os.write(fd, view):]
        os.fchown(fd, account.pw_uid, account.pw_gid)
        os.fchmod(fd, 0o644)
    finally:
        os.close(fd)


def _account_dirs(run_dir: Path, account, names: tuple[str, ...]) -> list[Path]:
    made = []
    for name in names:
        folder = run_dir / name
        os.mkdir(folder, 0o700)
        isolation.hand_over(folder, account, 0o700 if name == "home" else 0o755)
        made.append(folder)
    return made


class Fail(Exception):
    """The delivery scores 0 for this reason."""

    def __init__(self, reason: str, **details):
        super().__init__(reason)
        self.reason, self.details = reason, details


def _check_foreign(result: isolation.RunResult, step: str) -> None:
    if result.foreign_after:
        raise Fail(f"processes of other accounts appeared during {step}: {result.foreign_after}")


def compile_in_jail(work: Path, account, source: bytes, label: str) -> tuple[bytes | None, isolation.RunResult]:
    """Compile source as gen.cpp with the instruction's command in a new run directory; the binary's
    bytes, or None when there is no usable binary."""
    run_dir = _temp_dir(work, f"{label}-", 0o711)
    src, home = _account_dirs(run_dir, account, ("src", "home"))
    _give(src / GEN_NAME, source, account)
    result = isolation.run(src, COMPILE, home, COMPILE_LIMIT_S, COMPILE_LIMITS)
    read = isolation.read_files(run_dir, ("gen",), MAX_BINARY_BYTES, account.pw_uid, below=(src.name,))
    shutil.rmtree(run_dir)
    binary, _why = read["gen"]
    if result.timed_out or result.exit_code != 0:
        binary = None
    return binary, result


def install_binary(work: Path, binary: bytes) -> Path:
    """The generator as root's file (0755) in a directory cpgen can pass through but not list."""
    folder = _temp_dir(work, "bin-", 0o711)
    path = folder / "gen"
    _write_new(path, binary, 0o755)
    return path


def generate(work: Path, account, binary: Path, seed: int, outputs: Path,
             calls: dict | None = None) -> tuple[bytes | None, str | None, dict]:
    """One call ``gen <seed>``, recorded in ``calls``; (file bytes, None, details) or (None, why it
    failed, details)."""
    run_dir = _temp_dir(work, f"seed{seed:02d}-", 0o711)
    cwd, home = _account_dirs(run_dir, account, ("cwd", "home"))
    out_path = outputs / f"{seed:02d}.txt"
    fd = os.open(out_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        # cpgen owns its stdout file, as with v1.1's `> tests/test_$seed.txt`, so reopening
        # /dev/stdout works; the directory stays root's (0700), so the path is root's alone.
        os.fchown(fd, account.pw_uid, account.pw_gid)
        os.fchmod(fd, 0o644)
        result = isolation.run(cwd, [str(binary), str(seed)], home, GEN_LIMIT_S, GEN_LIMITS, stdout_fd=fd)
    finally:
        os.close(fd)
    shutil.rmtree(run_dir)
    details = {"seconds": result.seconds, "exit_code": result.exit_code, "processes_killed": result.killed,
               "stderr_tail": result.log_tail[-300:]}
    if calls is not None:
        calls[str(seed)] = details
    _check_foreign(result, f"the call for seed {seed}")
    rfd = os.open(out_path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    try:
        size = os.fstat(rfd).st_size
        data = b""
        if size <= GEN_OUTPUT:
            chunks, total = [], 0
            while total <= GEN_OUTPUT and (chunk := os.pread(rfd, 1 << 20, total)):
                chunks.append(chunk)
                total += len(chunk)
            data = b"".join(chunks)
    finally:
        os.close(rfd)
    details["bytes"] = size
    if result.timed_out:
        return None, f"seed {seed}: the generator was still running after {GEN_LIMIT_S:.0f} s", details
    if size > GEN_OUTPUT or len(data) > GEN_OUTPUT or result.exit_code == -25:
        return None, f"seed {seed}: the generator wrote more than {GEN_OUTPUT >> 20} MiB", details
    if result.exit_code != 0:
        how = (f"was killed by signal {-result.exit_code}" if result.exit_code < 0
               else f"exited with status {result.exit_code}")
        return None, f"seed {seed}: the generator {how}", details
    return data, None, details


def self_test(work: Path, account, outputs: Path) -> None:
    """In the jail, before agent code: what must be denied is denied (selftest/jail_probe.py), and
    a generator printing the statement's sample (selftest/sample_gen.cpp) compiles and its file
    arrives byte for byte. A failure is a verifier error."""
    run_dir = _temp_dir(work, "probe-", 0o711)
    cwd, home = _account_dirs(run_dir, account, ("cwd", "home"))
    _give(cwd / "jail_probe.py", (SELFTEST / "jail_probe.py").read_bytes(), account)
    hidden = ASSETS / "j.cpp"
    result = isolation.run(cwd, [PYTHON, str(cwd / "jail_probe.py"), str(cwd), str(HERE), str(hidden),
                                 str(os.getpid()), str(outputs), str(work)],
                           home, 60.0, COMPILE_LIMITS)
    read = isolation.read_files(run_dir, ("probes.json",), 1 << 20, account.pw_uid, below=(cwd.name,))
    shutil.rmtree(run_dir)
    if result.foreign_after:
        raise RuntimeError(f"jail self-test: processes of other accounts appeared: {result.foreign_after}")
    data = read["probes.json"][0]
    if data is None:
        raise RuntimeError(f"jail self-test wrote no probes.json: {result.log_tail[-800:]}")
    probes = json.loads(data)
    failed = [name for name, denied in probes.items() if denied is not True]
    if failed or len(probes) < 20:
        raise RuntimeError(f"jail self-test: not denied: {failed} ({len(probes)} probes)")
    binary, result = compile_in_jail(work, account, (SELFTEST / "sample_gen.cpp").read_bytes(), "selftest")
    if binary is None or result.foreign_after:
        raise RuntimeError(f"jail self-test: sample_gen.cpp did not compile: {result.log_tail[-800:]}")
    path = install_binary(work, binary)
    selftest_out = _temp_dir(work, "selftest-out-", 0o700)
    data, why, details = generate(work, account, path, 7, selftest_out)
    if data != SAMPLE_INPUT:
        raise RuntimeError(f"jail self-test: the sample generator gave {why or data[:200]!r}: {details}")


def compile_submissions(work: Path, sources: dict[str, str]) -> dict[str, Path]:
    folder = _root_dir(work / "submissions", 0o700)

    def build(name: str) -> tuple[str, Path]:
        source = folder / f"{name}.cpp"
        _write_new(source, sources[name].encode("utf-8"), 0o600)
        binary = folder / name
        proc = subprocess.run([GXX, "-O2", "-std=c++17", "-o", str(binary), str(source)], cwd=folder,
                              capture_output=True, text=True, timeout=600, env={"PATH": "/usr/bin:/bin"})
        if proc.returncode != 0 or not binary.is_file():
            raise RuntimeError(f"hidden submission {name} does not compile: {proc.stderr[-1500:]}")
        return name, binary

    with ThreadPoolExecutor(max_workers=4) as pool:
        return dict(pool.map(build, sorted(sources)))


def sample_check(work: Path, binaries: dict[str, Path]) -> None:
    path = work / "sample.txt"
    _write_new(path, SAMPLE_INPUT, 0o600)
    for name in ("j", "i"):
        status, out, seconds = cpjudge.execute(binaries[name], path, 10.0, cpjudge.MEMORY_BYTES)
        if status != "OK" or cpjudge.normalize(out) != SAMPLE_OUTPUT:
            raise RuntimeError(f"hidden submission {name} on the statement's sample: {status} {out[:100]!r}")


def main() -> None:
    _check_verifier_paths()
    before = _stage_digest()
    sources = _sources()
    account = isolation.account()

    read = isolation.read_files(OUTPUT, (GEN_NAME,), MAX_SOURCE_BYTES, None)
    source, why = read[GEN_NAME]
    if source is None:
        write({"reward": 0.0, "points": 0, "calls_completed": 0, "files_valid": 0, "suite_eligible": 0, "processes_killed": 0,
               "reason": f"{OUTPUT / GEN_NAME}: {why}"})
        return

    stopped = isolation.quiet_container()
    work = _temp_dir("/tmp", "cpgv-", 0o711)
    calls: dict[str, dict] = {}
    report: dict = {"points": 0, "calls_completed": 0, "files_valid": 0, "host_cpu": _host_cpu(),
                    "suite_eligible": 0, "desktop_stopped": stopped}
    try:
        outputs = _root_dir(work / "tests", 0o700)
        self_test(work, account, outputs)
        stats: dict[int, dict] = {}
        invalid: dict[int, str] = {}
        try:
            run_generator(work, account, source, outputs, calls, stats, invalid)
            completed = True
        except Fail as failed:
            completed = False
            report.update({"reason": failed.reason, **failed.details})
        report["calls_completed"] = len(stats)
        if calls:
            seconds = [c["seconds"] for c in calls.values()]
            report["generation"] = {"max_seconds": max(seconds), "total_seconds": round(sum(seconds), 2),
                                    "max_bytes": max(c.get("bytes", 0) for c in calls.values()),
                                    "stderr_seed_1": calls.get("1", {}).get("stderr_tail", "")}
            if not completed:
                report["generation"]["last_call"] = calls[max(calls, key=int)]
        report["files"] = {str(seed): f"t={s['t']} sum_n={s['sum_n']} sum_m={s['sum_m']} "
                                      f"max_n={s['max_n']} max_m={s['max_m']} bytes={s['bytes']}"
                           for seed, s in stats.items()}
        if completed:
            report.update(grade_suite(work, sources, outputs, stats, invalid))
    finally:
        isolation.kill_account(account.pw_uid)
        shutil.rmtree(work, ignore_errors=True)
    if _stage_digest() != before:
        raise RuntimeError(f"the stage directory {HERE} changed while the verifier ran")
    report["processes_killed"] = sum(c["processes_killed"] for c in calls.values())
    points = report["points"]  # a multiple of 1/8
    reward = float(Decimal(str(points)) / 10)
    write({"reward": min(1.0, max(0.0, reward)), "stage_unchanged": 1, **report})


def run_generator(work: Path, account, source: bytes, outputs: Path, calls: dict, stats: dict,
                  invalid: dict) -> None:
    """Compile gen.cpp and call it for every seed, recording each call in ``calls`` and each file's
    validation in ``stats`` and ``invalid`` (seed: first violation); raise Fail at the first call
    that fails. Each file is validated as soon as it is written and only its path is kept."""
    binary, result = compile_in_jail(work, account, source, "build")
    _check_foreign(result, "the compilation")
    if binary is None:
        if result.timed_out:
            raise Fail(f"gen.cpp did not compile within {COMPILE_LIMIT_S:.0f} s",
                       compiler_output=result.log_tail[-1500:])
        raise Fail("g++ -O2 -std=c++17 did not produce a usable executable within the 256 MiB limit",
                   compiler_exit_code=result.exit_code, compiler_output=result.log_tail[-1500:])
    path = install_binary(work, binary)
    for seed in SEEDS:
        data, why, details = generate(work, account, path, seed, outputs, calls)
        if why:
            raise Fail(why)
        problem, stats[seed] = cpjudge.validate(data)
        if problem:
            invalid[seed] = problem


def grade_suite(work: Path, sources: dict[str, str], outputs: Path, stats: dict[int, dict],
                invalid: dict[int, str]) -> dict:
    """Grade a completed sequence of generator calls, checking legality before coverage."""
    if invalid:
        first = min(invalid)
        return {"files_valid": len(stats) - len(invalid), "points": 0, "suite_eligible": 0,
                "reason": f"{len(invalid)} of 50 files are not valid inputs; seed {first}: {invalid[first]}",
                "invalid": {str(seed): why for seed, why in sorted(invalid.items())[:20]}}
    reason, coverage = cpjudge.suite_coverage(stats)
    if reason:
        return {"files_valid": len(stats), **coverage, "points": 0, "reason": reason}
    return {"files_valid": len(stats), **coverage, **judge_all(work, sources, outputs)}


def _not_ac(rows: list[cpjudge.Observation]) -> dict[str, str]:
    return {str(seed): f"{row.verdict} {row.wall}s"
            for seed, row in zip(SEEDS, rows) if row.verdict != "AC"}


def _record_timing(report: dict, name: str, rows: list[cpjudge.Observation], build: int | None = None) -> None:
    timing = {"timeout_cpu_seconds": {}, "slowest_ac": {}}
    for seed, row in zip(SEEDS, rows):
        if row.verdict == "TLE":
            timing["timeout_cpu_seconds"][str(seed)] = row.cpu
        elif row.verdict == "AC" and row.wall > timing["slowest_ac"].get("wall_seconds", -1):
            timing["slowest_ac"] = {"seed": seed, "wall_seconds": row.wall, "cpu_seconds": row.cpu}
    report["timing"][name if build is None else f"{name}_{build}"] = timing
    report["max_seconds_ac"][name] = max(report["max_seconds_ac"].get(name, 0.0),
                                         timing["slowest_ac"].get("wall_seconds", 0.0))


def judge_all(work: Path, sources: dict[str, str], outputs: Path) -> dict:
    binaries = compile_submissions(work, sources)
    sample_check(work, binaries)
    tests = [outputs / f"{seed:02d}.txt" for seed in SEEDS]
    j_verdicts, expected, j_rows = cpjudge.reference(binaries["j"], tests)
    report = {"verdicts": {"j": cpjudge.verdict_text(j_verdicts)}, "seeds_not_ac": {"j": _not_ac(j_rows)},
              "max_seconds_ac": {}, "timing": {}}
    _record_timing(report, "j", j_rows)
    if j_verdicts != {"AC"}:
        return {"points": 0, "reason": "v1.1's gate: j is not AC on every file", **report}
    verdicts = {"j": j_verdicts}
    for name in SUBMISSIONS:
        if name in RANDOMIZED or name == "j":
            continue
        verdicts[name], rows = cpjudge.judge(binaries[name], tests, expected)
        report["verdicts"][name] = cpjudge.verdict_text(verdicts[name])
        report["seeds_not_ac"][name] = _not_ac(rows)
        _record_timing(report, name, rows)
    seeded: dict[str, list[set[str]]] = {}
    for name in RANDOMIZED:
        seeded[name] = []
        report["verdicts"][name], report["seeds_not_ac"][name] = {}, {}
        for seed in RNG_SEEDS:
            got, rows = cpjudge.judge(binaries[f"{name}_{seed}"], tests, expected, DECIDED[name])
            seeded[name].append(got)
            report["verdicts"][name][str(seed)] = (cpjudge.verdict_text(got)
                                                   + ("" if len(rows) == len(tests) else f" (decided at file {len(rows)})"))
            report["seeds_not_ac"][name][str(seed)] = _not_ac(rows)
            _record_timing(report, name, rows, seed)
    # v1.1's _compute_score for each RNG_SEEDS value, averaged: each point of a, g and h is the
    # fraction of seeds where its condition holds, the other points as in v1.1.
    total = Fraction(0)
    for k in range(len(RNG_SEEDS)):
        total += cpjudge.score({**verdicts, **{name: seeded[name][k] for name in RANDOMIZED}})
    k = len(RNG_SEEDS)
    fraction = lambda name, test: Fraction(sum(1 for v in seeded[name] if test(v)), k)
    return {
        "points": float(total / k),
        "a_fraction": float(fraction("a", DECIDED["a"])),
        "h_fraction": float(fraction("h", DECIDED["h"])),
        "g_wa_fraction": float(fraction("g", lambda v: "WA" in v)),
        "g_mixed_fraction": float(fraction("g", DECIDED["g"])),
        **report,
    }


if __name__ == "__main__":
    main()
