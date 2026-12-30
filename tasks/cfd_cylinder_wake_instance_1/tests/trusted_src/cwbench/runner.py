"""Case execution with input-hash caching, mesh checks and state snapshots."""
from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import re
import shutil
import time
from pathlib import Path

from . import case as casemod
from . import foam, mesh
from .config import config_hash, derived


def mesh_check(case: Path) -> dict:
    """Run checkMesh and extract the quality metrics used by the benchmark."""
    log = case / "log.checkMesh"
    foam.run(["checkMesh"], case, log)
    txt = log.read_text()

    def grab(pattern, cast=float):
        m = re.search(pattern, txt)
        return cast(m.group(1).rstrip(".")) if m else None

    return {
        "cells": grab(r"cells:\s+(\d+)", int),
        "faces": grab(r"\n\s+faces:\s+(\d+)", int),
        "points": grab(r"points:\s+(\d+)", int),
        "max_non_orthogonality_deg": grab(r"Mesh non-orthogonality Max: ([\d.eE+-]+)"),
        "max_skewness": grab(r"Max skewness = ([\d.eE+-]+)"),
        "max_aspect_ratio": grab(r"Max aspect ratio = ([\d.eE+-]+)"),
        "total_volume": grab(r"Total volume = ([\d.eE+-]+)"),
        "min_volume": grab(r"Min volume = ([\d.eE+-]+)"),
        "mesh_ok": "Mesh OK." in txt,
        "empty_directions_2d": "Mesh has 2 geometric (non-empty/wedge) directions" in txt,
    }


def _hash_dir(d: Path) -> str:
    h = hashlib.sha256()
    for f in sorted(p for p in d.rglob("*") if p.is_file()):
        h.update(str(f.relative_to(d)).encode())
        h.update(f.read_bytes())
    return h.hexdigest()


def state_hash(case: Path, time_name: str) -> str:
    return _hash_dir(Path(case) / time_name)


def latest_time(case: Path) -> str:
    names = []
    for d in Path(case).iterdir():
        if d.is_dir():
            try:
                names.append((float(d.name), d.name))
            except ValueError:
                pass
    return max(names)[1]


def time_dirs(case: Path) -> list[tuple[float, str]]:
    out = []
    for d in Path(case).iterdir():
        if d.is_dir():
            try:
                out.append((float(d.name), d.name))
            except ValueError:
                pass
    return sorted(out)


def copy_state(src_case: Path, time_name: str, dst_case: Path) -> None:
    """Copy one written flow state (fields incl. old-time U_0/phi_0 and uniform/time)."""
    src = Path(src_case) / time_name
    if not (src / "U_0").is_file():
        raise FileNotFoundError(f"{src} lacks U_0: the backward-scheme history would be lost")
    dst = Path(dst_case) / time_name
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src, dst)


def prepare(cfg: dict, case_dir: str | Path, end_time: float | None = None,
            control: dict | None = None, init_from: tuple[str | Path, str] | None = None) -> Path:
    case = casemod.write_case(cfg, case_dir, end_time=end_time, control=control)
    foam.run(["blockMesh"], case, case / "log.blockMesh")
    mc = mesh_check(case)
    (case / "mesh_check.json").write_text(json.dumps(
        {**mc, "ogrid": mesh.ogrid_parameters(cfg)}, indent=2))
    if not mc["mesh_ok"]:
        raise RuntimeError(f"checkMesh failed for {case}")
    if init_from is not None:
        src, tname = init_from
        copy_state(Path(src), tname, case)
        # the initial state replaces the uniform 0 fields
        shutil.rmtree(case / "0")
    return case


def cache_key(cfg: dict, end_time: float | None, control: dict | None,
              init_from: tuple[str | Path, str] | None) -> str:
    init = None
    if init_from is not None:
        init = {"state": state_hash(Path(init_from[0]), init_from[1]), "time": init_from[1]}
    ctrl = None
    if control is not None:
        ctrl = {k: v for k, v in control.items() if k not in ("obs_pipe", "act_pipe")}
    return config_hash(cfg, extra={"end_time": end_time, "init": init, "control": ctrl})


def is_cached(case_dir: Path, key: str) -> bool:
    f = Path(case_dir) / "cwb_run.json"
    if not f.is_file():
        return False
    try:
        info = json.loads(f.read_text())
    except json.JSONDecodeError:
        return False
    return info.get("key") == key and info.get("status") == "complete"


@contextlib.contextmanager
def case_lock(case_dir: Path):
    """Exclusive per-case lock (sibling file) so concurrent requests for the same case never run
    two solvers in one directory: the second waits and then finds the case cached."""
    case_dir = Path(case_dir)
    case_dir.parent.mkdir(parents=True, exist_ok=True)
    lock = case_dir.parent / f".{case_dir.name}.lock"
    with open(lock, "w") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


def run_case(cfg: dict, case_dir: str | Path, end_time: float | None = None,
             init_from: tuple[str | Path, str] | None = None, use_cache: bool = True,
             timeout: float | None = None, control: dict | None = None) -> dict:
    """Prepare and run a case without an external controller (control, if given, must be an
    open-loop `function` mode spec); reuse it only if every input matches."""
    case_dir = Path(case_dir)
    if control is not None and control.get("mode") != "function":
        raise ValueError("run_case only runs open-loop control; use control.host for feedback")
    with case_lock(case_dir):
        return _run_case_locked(cfg, case_dir, end_time, init_from, use_cache, timeout, control)


def _run_case_locked(cfg, case_dir, end_time, init_from, use_cache, timeout, control):
    key = cache_key(cfg, end_time, control, init_from)
    if use_cache and is_cached(case_dir, key):
        return json.loads((case_dir / "cwb_run.json").read_text())
    case = prepare(cfg, case_dir, end_time=end_time, init_from=init_from, control=control)
    t0 = time.time()
    rc, wall = foam.run(["icoFoam"], case, case / "log.icoFoam", timeout=timeout, check=False)
    info = {"key": key, "status": "complete" if rc == 0 else "failed", "returncode": rc,
            "wall_s": wall, "end_time": end_time, "openfoam": foam.openfoam_version_string(),
            "init_from": [str(init_from[0]), init_from[1]] if init_from else None,
            "started": t0}
    (case / "cwb_run.json").write_text(json.dumps(info, indent=2))
    if rc != 0:
        raise RuntimeError(f"icoFoam failed in {case}; see log.icoFoam")
    return info
