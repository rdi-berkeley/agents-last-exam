"""Configuration loading, merging, validation and hashing.

One YAML file (configs/benchmark.yaml) defines physics, geometry, mesh, numerics, sensors and
analysis settings.  Stage files and command-line overrides are deep-merged on top of it.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import os
from pathlib import Path
from typing import Any, Iterable

import yaml

PKG_ROOT = Path(__file__).resolve().parent
PROJECT_ROOT = PKG_ROOT.parent.parent
DEFAULT_CONFIG = PROJECT_ROOT / "configs" / "benchmark.yaml"


def deep_merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def set_dotted(cfg: dict, dotted: str, value: Any) -> None:
    keys = dotted.split(".")
    d = cfg
    for k in keys[:-1]:
        d = d.setdefault(k, {})
    d[keys[-1]] = value


def parse_override(text: str) -> tuple[str, Any]:
    """'physics.Re=120' -> ('physics.Re', 120.0); value parsed as YAML."""
    if "=" not in text:
        raise ValueError(f"override must be key=value, got {text!r}")
    k, v = text.split("=", 1)
    return k.strip(), yaml.safe_load(v)


def load_config(*files: str | os.PathLike, overrides: Iterable[str] = (),
                base: str | os.PathLike | None = None) -> dict:
    base_path = Path(base) if base else DEFAULT_CONFIG
    cfg = yaml.safe_load(base_path.read_text())
    for f in files:
        if f is None:
            continue
        cfg = deep_merge(cfg, yaml.safe_load(Path(f).read_text()) or {})
    for o in overrides:
        k, v = parse_override(o)
        set_dotted(cfg, k, v)
    validate(cfg)
    return cfg


def mesh_level(cfg: dict) -> dict:
    lv = cfg["mesh"]["level"]
    levels = cfg["mesh"]["levels"]
    if isinstance(lv, dict):
        return dict(lv)
    if lv not in levels:
        raise ValueError(f"unknown mesh level {lv!r}; known: {sorted(levels)}")
    return dict(levels[lv])


def derived(cfg: dict) -> dict:
    """Quantities derived from the configuration (never set by hand)."""
    ph, geo = cfg["physics"], cfg["geometry"]
    lvl = mesh_level(cfg)
    U, D, Re = float(ph["U_ref"]), float(ph["D"]), float(ph["Re"])
    nu = U * D / Re
    dt = float(cfg["numerics"].get("dt") or lvl["dt"])
    t_ref = D / U
    return {
        "nu": nu,
        "dt": dt,
        "dt_star": dt / t_ref,
        "t_ref": t_ref,
        "span": float(geo["span"]),
        "A_ref": D * float(geo["span"]),
        "q_ref": 0.5 * float(ph["rho"]) * U * U,
        "blockage": D / (2.0 * float(geo["far_field_radius"])),
        "omega_per_alpha": 2.0 * U / D,
    }


def validate(cfg: dict) -> None:
    ph, geo, num = cfg["physics"], cfg["geometry"], cfg["numerics"]
    for key in ("U_ref", "D", "rho", "Re"):
        if not (isinstance(ph[key], (int, float)) and ph[key] > 0 and math.isfinite(ph[key])):
            raise ValueError(f"physics.{key} must be a positive number")
    if ph.get("pressure_variable") != "kinematic":
        raise ValueError("icoFoam solves for kinematic pressure; physics.pressure_variable must be 'kinematic'")
    if float(geo["far_field_radius"]) <= 2.0 * float(ph["D"]):
        raise ValueError("far_field_radius must exceed 2 D")
    if float(geo["span"]) <= 0:
        raise ValueError("geometry.span must be positive")
    lvl = mesh_level(cfg)
    if int(lvl["n_theta"]) % 4:
        raise ValueError("n_theta must be a multiple of 4")
    if not (1.0 < float(lvl["growth"]) < 1.3):
        raise ValueError("radial growth ratio must be in (1, 1.3)")
    if num.get("dt") is not None and float(num["dt"]) <= 0:
        raise ValueError("numerics.dt must be positive")


def _canonical(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str)


RUN_SECTIONS = ("physics", "geometry", "numerics", "run", "outputs")


def run_relevant(cfg: dict) -> dict:
    """The part of a configuration that determines a solver run: physics, geometry, the resolved
    mesh level, numerics, run protocol (kick, inlet modulation, wall condition, end time) and the
    sampled outputs.  Protocol sections of other stages do not enter the key."""
    out = {k: cfg[k] for k in RUN_SECTIONS}
    out["mesh"] = mesh_level(cfg)
    return out


def config_hash(cfg: dict, extra: Any = None) -> str:
    """Cache key: run-relevant configuration + derived quantities + software identity + extras
    (end time, initial-state hash, controller specification)."""
    payload = {"cfg": run_relevant(cfg), "derived": derived(cfg), "extra": extra,
               "software": software_identity(), "key_version": 2}
    return hashlib.sha256(_canonical(payload).encode()).hexdigest()


def software_identity() -> dict:
    from . import foam  # local import to avoid a cycle
    return {"openfoam": foam.openfoam_version_string(), "cwbench": "1.0.0"}


def dump(cfg: dict, path: str | os.PathLike) -> None:
    Path(path).write_text(yaml.safe_dump(cfg, sort_keys=False))
