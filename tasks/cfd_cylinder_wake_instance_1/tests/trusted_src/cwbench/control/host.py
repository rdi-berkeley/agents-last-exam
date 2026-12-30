"""Controller host: runs icoFoam with the cwbControlInterface function object and exchanges
sensor readings / actuation commands with a submitted controller through named pipes.

The host is trusted benchmark infrastructure.  It adds sensor noise and delay (seeded), keeps
the controller in a separate worker process, enforces the actuator bounds (clipping and
recording every violation) and logs everything that was measured, delivered and applied.
"""
from __future__ import annotations

import csv
import json
import math
import os
import re
import select
import subprocess
import sys
import threading
import time
from pathlib import Path

import numpy as np

from .. import foam, runner
from ..config import derived

WORKER = Path(__file__).resolve().parent / "worker.py"


def control_settings(cfg: dict) -> dict:
    c = cfg["control"]
    d = derived(cfg)
    n = c["period_s"] / d["dt"]
    if abs(n - round(n)) > 1e-6:
        raise ValueError(f"control period {c['period_s']} s is not a multiple of dt {d['dt']} s")
    return {"interval_steps": int(round(n)), "period_s": float(c["period_s"]),
            "period_star": float(c["period_s"]) / d["t_ref"]}


def public_spec(cfg: dict, t_start: float, controller_dir: str) -> dict:
    c = cfg["control"]
    s = control_settings(cfg)
    ph = cfg["physics"]
    return {"U_ref": float(ph["U_ref"]), "D": float(ph["D"]), "rho": float(ph["rho"]),
            "span": float(cfg["geometry"]["span"]),
            "period_s": s["period_s"], "period_star": s["period_star"],
            "alpha_max": float(c["alpha_max"]), "rate_max": float(c["rate_max"]),
            "velocity_probes": [list(map(float, p)) for p in c["probes"]],
            "tap_angles_deg": [float(a) for a in c["surface_pressure_angles_deg"]],
            "t_start": float(t_start), "controller_dir": str(controller_dir)}


def snapshot_time(case: Path, time_name: str) -> float:
    txt = (Path(case) / time_name / "uniform" / "time").read_text()
    m = re.search(r"\n\s*value\s+([-+0-9.eE]+);", txt)
    return float(m.group(1)) if m else float(time_name)


class WorkerError(RuntimeError):
    pass


class Worker:
    def __init__(self, controller_dir: Path, prefix: list[str] | None, env: dict | None,
                 timeout: float, stderr_path: Path, worker_script: Path | None = None):
        cmd = list(prefix or []) + [sys.executable, "-I", str(worker_script or WORKER), str(controller_dir)]
        self.stderr = open(stderr_path, "w")
        self.timeout = timeout
        self.max_latency = 0.0
        self.proc = None
        try:
            self.proc = subprocess.Popen(cmd, cwd=str(controller_dir), stdin=subprocess.PIPE,
                                         stdout=subprocess.PIPE, stderr=self.stderr,
                                         env=env, text=True, bufsize=1)
            if self.read_reply(startup=True) != {"ready": True}:
                raise RuntimeError("trusted controller worker did not initialize")
        except BaseException:
            if self.proc is not None:
                if self.proc.poll() is None:
                    self.proc.kill()
                self.proc.wait()
            self.stderr.close()
            raise

    def call(self, msg: dict) -> dict:
        t0 = time.time()
        self.proc.stdin.write(json.dumps(msg) + "\n")
        self.proc.stdin.flush()
        rep = self.read_reply()
        self.max_latency = max(self.max_latency, time.time() - t0)
        if msg["cmd"] == "init" and rep.get("ok") is not True:
            raise WorkerError("controller initialization response is invalid")
        if msg["cmd"] == "act" and (isinstance(rep.get("alpha"), bool)
                                    or not isinstance(rep.get("alpha"), (int, float))):
            raise WorkerError("controller command is not numeric")
        return rep

    def read_reply(self, startup=False):
        r, _, _ = select.select([self.proc.stdout], [], [], self.timeout)
        if not r:
            if startup:
                raise RuntimeError("trusted controller worker startup timed out")
            raise WorkerError(f"controller did not answer within {self.timeout} s")
        line = self.proc.stdout.readline()
        if not line:
            self.stderr.flush()
            with open(self.stderr.name, "rb") as stream:
                stream.seek(0, os.SEEK_END)
                stream.seek(max(0, stream.tell() - 2048))
                detail = stream.read().decode("utf-8", errors="replace")
            raise RuntimeError("trusted controller worker exited without a response: " + detail)
        try:
            rep = json.loads(line)
        except json.JSONDecodeError as exc:
            if startup:
                raise RuntimeError("invalid trusted-worker startup response") from exc
            raise WorkerError("invalid controller JSON response") from exc
        if not isinstance(rep, dict):
            if startup:
                raise RuntimeError("invalid trusted-worker startup response")
            raise WorkerError("controller response is not an object")
        if "error" in rep:
            if rep.get("candidate_error") is not True:
                raise RuntimeError("unclassified worker failure: " + str(rep["error"]))
            raise WorkerError(str(rep["error"]) + "\n" + str(rep.get("trace", "")))
        return rep

    def close(self):
        try:
            self.proc.stdin.write(json.dumps({"cmd": "end"}) + "\n")
            self.proc.stdin.flush()
        except BrokenPipeError:
            pass
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
        try:
            self.proc.stdin.close()
        except BrokenPipeError:
            pass
        self.proc.stdout.close()
        self.stderr.close()


def _open_pipe(path: Path, mode: str, solver: subprocess.Popen, timeout: float):
    box = {}

    def opener():
        try:
            box["f"] = open(path, mode, buffering=1)
        except Exception as exc:  # pragma: no cover
            box["e"] = exc

    th = threading.Thread(target=opener, daemon=True)
    th.start()
    t0 = time.time()
    while th.is_alive():
        th.join(0.05)
        if solver.poll() is not None and th.is_alive():
            # unblock the opener and report the solver failure
            try:
                os.close(os.open(path, os.O_WRONLY | os.O_NONBLOCK if mode == "r" else os.O_RDONLY | os.O_NONBLOCK))
            except OSError:
                pass
            th.join(1)
            raise RuntimeError("solver exited before connecting to the controller pipes")
        if time.time() - t0 > timeout:
            raise RuntimeError("timeout while connecting controller pipes")
    if "e" in box:
        raise box["e"]
    return box["f"]


def run_controlled(cfg: dict, case_dir: str | Path, init_from: tuple[str | Path, str],
                   end_time: float, controller_dir: str | Path, scenario: dict,
                   worker_prefix: list[str] | None = None, worker_env: dict | None = None,
                   act_timeout: float = 10.0, solver_timeout: float | None = None,
                   worker_script: Path | None = None) -> dict:
    """Run one closed-loop scenario from a written flow state; returns a summary dict."""
    case_dir = Path(case_dir)
    controller_dir = Path(controller_dir).resolve()
    s = control_settings(cfg)
    c = cfg["control"]
    t_start = snapshot_time(Path(init_from[0]), init_from[1])
    pipes = case_dir.resolve().parent / f".{case_dir.name}_pipes"
    control = {"mode": "fifo", "interval_steps": s["interval_steps"], "start_time": t_start,
               "probes": c["probes"], "surface_pressure_angles_deg": c["surface_pressure_angles_deg"],
               "obs_pipe": str(pipes / "obs"), "act_pipe": str(pipes / "act")}
    case = runner.prepare(cfg, case_dir, end_time=end_time, control=control, init_from=init_from)
    case_init_sha = runner.state_hash(case, init_from[1])      # the state the solver will start from
    pipes.mkdir(exist_ok=True)
    for f in ("obs", "act"):
        if (pipes / f).exists():
            (pipes / f).unlink()
        os.mkfifo(pipes / f)

    d = derived(cfg)
    npr, ntap = len(c["probes"]), len(c["surface_pressure_angles_deg"])
    alpha_max, rate_max = float(c["alpha_max"]), float(c["rate_max"])
    max_step = rate_max * s["period_star"]
    rng = np.random.default_rng(int(scenario.get("seed", 0)))
    sig_u, sig_p = float(scenario.get("noise_u", 0.0)), float(scenario.get("noise_p", 0.0))
    delay = int(scenario.get("delay", 0))

    env = worker_env if worker_env is not None else {"PATH": "/usr/bin:/bin", "HOME": str(controller_dir),
                                                      "OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1"}
    worker = None
    spec = public_spec(cfg, t_start, str(controller_dir))
    status, error = "complete", None
    rows_true, rows_deliv, rows_act = [], [], []
    noisy_hist = []
    t_wall = time.time()
    solver = None
    log = obs_f = act_f = None
    try:
        worker = Worker(controller_dir, worker_prefix, env, act_timeout, case / "log.controller", worker_script)
        worker.call({"cmd": "init", "spec": spec})
        log = open(case / "log.icoFoam", "w")
        solver = subprocess.Popen(["icoFoam"], cwd=case, env=foam.foam_env(), stdout=log,
                                  stderr=subprocess.STDOUT)
        obs_f = _open_pipe(pipes / "obs", "r", solver, 600)
        act_f = _open_pipe(pipes / "act", "w", solver, 600)
        while True:
            line = obs_f.readline()
            if not line:
                if solver.poll() not in (None, 0):
                    raise RuntimeError("solver failed during the controlled run")
                break
            parts = line.split()
            if parts[0] == "END":
                break
            if parts[0] != "OBS":
                raise RuntimeError(f"unexpected message from solver: {line[:80]}")
            vals = [float(x) for x in parts[1:]]
            k, t, a_now = int(vals[0]), vals[1], vals[2]
            u = np.array(vals[3:3 + 2 * npr]).reshape(npr, 2)
            p = np.array(vals[3 + 2 * npr:3 + 2 * npr + ntap])
            Fx, Fy, Mz = vals[3 + 2 * npr + ntap:6 + 2 * npr + ntap]
            rows_true.append([k, t, a_now, *u.ravel(), *p, Fx, Fy, Mz])
            un = u + sig_u * rng.standard_normal(u.shape)
            pn = p + sig_p * rng.standard_normal(p.shape)
            noisy_hist.append((un, pn))
            ud, pd = noisy_hist[max(0, k - delay)]
            rows_deliv.append([k, t, a_now, *ud.ravel(), *pd])
            obs = {"k": k, "t": t, "t_star": t / d["t_ref"], "alpha": a_now,
                   "u": ud.tolist(), "p": pd.tolist()}
            raw = worker.call({"cmd": "act", "obs": obs})["alpha"]
            cmd = raw if math.isfinite(raw) else a_now
            v_bound = abs(cmd) > alpha_max + 1e-12
            cmd = min(max(cmd, -alpha_max), alpha_max)
            v_rate = abs(cmd - a_now) > max_step + 1e-12
            cmd = min(max(cmd, a_now - max_step), a_now + max_step)
            rows_act.append([k, t, t / d["t_ref"], a_now, raw, cmd, int(v_bound), int(v_rate),
                             int(not math.isfinite(raw))])
            act_f.write(f"ACT {cmd!r}\n")
            act_f.flush()
        rc = solver.wait(timeout=solver_timeout)
        if rc != 0:
            raise RuntimeError(f"icoFoam exited with {rc}")
    except WorkerError as exc:
        status, error = "failed", f"{type(exc).__name__}: {exc}"
    finally:
        if solver is not None and solver.poll() is None:
            solver.kill()
            solver.wait()
        if worker is not None:
            worker.close()
        for stream in (obs_f, act_f, log):
            if stream is not None:
                stream.close()
        for f in ("obs", "act"):
            (pipes / f).unlink(missing_ok=True)
        pipes.rmdir()

    probe_cols = [f"{ax}{i}" for i in range(npr) for ax in ("ux", "uy")]
    tap_cols = [f"p{i}" for i in range(ntap)]
    with open(case / "obs_true.csv", "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["k", "t", "alpha", *probe_cols, *tap_cols, "Fx", "Fy", "Mz"])
        w.writerows(rows_true)
    with open(case / "obs_delivered.csv", "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["k", "t", "alpha", *probe_cols, *tap_cols])
        w.writerows(rows_deliv)
    with open(case / "actions.csv", "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["k", "t", "t_star", "alpha_applied", "alpha_cmd_raw", "alpha_cmd",
                    "violation_bound", "violation_rate", "nonfinite"])
        w.writerows(rows_act)
    summary = {"status": status, "error": error, "n_commands": len(rows_act),
               "violations_bound": int(sum(r[6] for r in rows_act)),
               "violations_rate": int(sum(r[7] for r in rows_act)),
               "nonfinite_commands": int(sum(r[8] for r in rows_act)),
               "wall_s": time.time() - t_wall, "max_controller_latency_s": worker.max_latency,
               "t_start": t_start, "end_time": end_time, "interval_steps": s["interval_steps"],
               "init_from": [str(init_from[0]), init_from[1]],
               "init_state_sha256": runner.state_hash(Path(init_from[0]), init_from[1]),
               "case_init_sha256": case_init_sha}
    (case / "host_summary.json").write_text(json.dumps(summary, indent=2))
    return summary
