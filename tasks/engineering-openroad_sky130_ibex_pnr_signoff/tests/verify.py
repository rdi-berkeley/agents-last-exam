"""Rebuild the submitted config.mk twice from the pristine starter and score v1.1's 12 gates.

1. output/config.mk and output/JOURNAL.md must exist (else 0, as in v1.1). The config is read
   by config_grammar (never included or executed); outside the grammar or the allowlist it
   scores 0 with the reason. A canonical config.mk is written from what was accepted.
2. Two rebuilds in fresh copies of the starter (assets/starter_project), each `make all`, `make
   drc`, `make lvs` of /OpenROAD-flow-scripts/flow with the starter Makefile's arguments (what
   its `make run` does, stopping at the first failed step), run
   as the unprivileged account `flowrun` with NUM_CORES=4: the nominal one, and one with
   `OR_SEED=20260417 OR_K=1.0` on the make command line (20260418 when the config itself sets
   OR_SEED=20260417). OR_SEED alone does nothing in detailed routing; OR_K=1.0 makes the seed
   perturb it. Nothing the agent wrote other than config.mk enters a flow tree.
3. This process reads the reports of those trees, never following links, and scores G1-G8
   (nominal) and G9 (perturbed) using final JSON timing metrics, G10-G11 from the submitted
   snapshots, numeric reports and journal, G12 from step 1 (orfs_score.py). For G10-G11 only,
   replay at most one additional canonical snapshot under the same limits. G10-G12 are scaled by the
   fraction of G1-G9's 80 points earned. reward = total / 100, at most SIGNOFF_CAP (0.5) when
   the nominal rebuild does not meet signoff: its KLayout DRC count is not 0 (or missing) or
   its LVS verdict is not a match. v1.1 required DRC full credit only for its pass flag, which
   the reward ignored, so a layout with thousands of DRC violations kept most of its score.

Each rebuild has a cap of REBUILD_CAP_S (10,800 s, 3 h; the slowest valid rebuild measured on the
loaded calibration host took 5,418 s): at the cap the flow is killed and the reports that
exist by then are scored, so a configuration that never finishes earns what it produced, and
a perturbed rebuild stopped at the cap scores G9 0, as one that exits non-zero does. v1.1's
budget of 7,200 s for both flows together, past which the whole submission scored 0, is gone.
[verifier].timeout_sec is above three times the cap. A flow step killed for memory (exit 137), out
of disk, or by an illegal instruction is an infrastructure error: it raises and no reward is
written.
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import time
from pathlib import Path

import yaml
from orbit_verify import write

import config_grammar
import orfs_score as score
import safe_io

TASK = Path("/media/user/data/agenthle/engineering/openroad_sky130_ibex_pnr_signoff/base")
OUTPUT = TASK / "output"
STARTER = Path("assets/starter_project").resolve()
ALLOWLIST = Path("allowed_variables.txt")
ORFS_FLOW = "/OpenROAD-flow-scripts/flow"
VARIABLES_YAML = Path(ORFS_FLOW) / "scripts" / "variables.yaml"
WORK_ROOT = Path("/var/tmp/orfs-verify")
FLOW_USER = "flowrun"
RESEED = 20260417
OR_K_RESEED = "1.0"
REBUILD_CAP_S = 10_800
SIGNOFF_CAP = 0.5
CONFIG_REL = "flow/designs/sky130hd/ibex/config.mk"
INFRA_MARKERS = (
    "no space left on device", "disk quota exceeded", "read-only file system",
    "cannot allocate memory", "std::bad_alloc", "error 137", "illegal instruction",
)
STAGE_OUTPUTS = {
    "drc": ["flow/reports/sky130hd/ibex/base/6_drc.lyrdb", "flow/reports/sky130hd/ibex/base/6_drc_count.rpt",
            "flow/logs/sky130hd/ibex/base/6_drc.log"],
    "lvs": ["flow/logs/sky130hd/ibex/base/6_lvs.log", "flow/reports/sky130hd/ibex/base/6_lvs.lvsdb"],
}


class InfrastructureError(RuntimeError):
    """The rebuild failed for a reason that is not the submission's (resources, host CPU)."""


def flow_env(home: Path, tmp: Path) -> dict[str, str]:
    return {
        "PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
        "HOME": str(home), "USER": FLOW_USER, "LOGNAME": FLOW_USER, "SHELL": "/bin/bash",
        "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8", "TMPDIR": str(tmp),
        "NUM_CORES": "4", "OMP_NUM_THREADS": "4", "MKL_NUM_THREADS": "4", "OPENBLAS_NUM_THREADS": "4",
    }


def run_flow(name: str, config_text: str, extra: list[str]) -> dict:
    """One rebuild as `flowrun`; returns the tree, each step's exit code and seconds."""
    root = WORK_ROOT / name
    if root.exists():
        shutil.rmtree(root)
    tree = root / "starter_project"
    shutil.copytree(STARTER, tree, symlinks=True)
    for path in tree.rglob("*"):
        if path.is_symlink():
            raise RuntimeError(f"starter copy holds a link: {path}")
    (tree / CONFIG_REL).write_text(config_text)
    home, tmp = root / "home", root / "tmp"
    writable = [home, tmp] + [tree / "flow" / d for d in ("logs", "results", "reports", "objects")]
    for d in writable:
        d.mkdir(parents=True, exist_ok=True)
        shutil.chown(d, FLOW_USER, FLOW_USER)
    # LEC_CHECK=0 on the command line overrides the submitted config.mk: kepler-formal, the
    # optional equivalence check, uses AVX-512 and dies in CTS on CPUs without it, and it changes
    # neither the layout nor any graded metric, so every host rebuilds the same way.
    orfs_args = [
        f"DESIGN_CONFIG={tree / CONFIG_REL}", f"WORK_HOME={tree / 'flow'}",
        f"DESIGN_HOME={tree / 'flow/designs/sky130hd/ibex'}", f"PLATFORM_HOME={tree / 'flow/platforms'}",
        f"FLOW_HOME={ORFS_FLOW}", "LEC_CHECK=0", "SKIP_REPORT_METRICS=0",
    ]
    steps = []
    timed_out = False
    deadline = time.monotonic() + REBUILD_CAP_S
    as_flow_user = ["setpriv", f"--reuid={FLOW_USER}", f"--regid={FLOW_USER}", "--clear-groups", "--"]
    for target in ("all", "drc", "lvs"):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            timed_out = True
            print(f"[{name}] rebuild cap of {REBUILD_CAP_S} s reached before make {target}", flush=True)
            break
        if STAGE_OUTPUTS.get(target):
            # make must rerun the check, never trust an output already in the tree; removed as
            # the flow account, inside the tree that account writes.
            subprocess.run(as_flow_user + ["rm", "-f", *(str(tree / rel) for rel in STAGE_OUTPUTS[target])],
                           env=flow_env(home, tmp), check=True)
        log = root / f"make_{target}.log"
        cmd = as_flow_user + ["make", "-C", ORFS_FLOW, *orfs_args, *extra, target]
        started = time.monotonic()
        with log.open("wb") as out:
            proc = subprocess.Popen(cmd, cwd=tree, env=flow_env(home, tmp), stdin=subprocess.DEVNULL,
                                    stdout=out, stderr=subprocess.STDOUT, start_new_session=True)
            try:
                rc = proc.wait(timeout=remaining)
            except subprocess.TimeoutExpired:
                timed_out = True
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                subprocess.run(["pkill", "-KILL", "-u", FLOW_USER], check=False)
                proc.wait()
                rc = None
        subprocess.run(["pkill", "-KILL", "-u", FLOW_USER], check=False)
        seconds = round(time.monotonic() - started, 1)
        steps.append({"target": target, "rc": rc, "seconds": seconds})
        if timed_out:
            print(f"[{name}] make {target}: stopped at the rebuild cap of {REBUILD_CAP_S} s after "
                  f"{seconds} s; scoring what exists", flush=True)
            time.sleep(2)  # let the killed processes go before the reports are read
            break
        print(f"[{name}] make {target}: rc={rc} after {seconds} s", flush=True)
        if rc != 0:
            with log.open("rb") as fh:
                fh.seek(max(0, log.stat().st_size - 65536))
                tail = fh.read().decode("utf-8", errors="replace")
            print(tail[-4000:], flush=True)
            lowered = tail.lower()
            hit = next((marker for marker in INFRA_MARKERS if marker in lowered), None)
            if hit or rc < 0:
                raise InfrastructureError(f"{name} rebuild, make {target}: {hit or f'signal {-rc}'}")
            break  # as the starter's `make run`: a failed step ends the rebuild
    return {"tree": tree, "steps": steps, "timed_out": timed_out}


def load_defaults(starter: Path) -> dict[str, tuple[str, ...]]:
    """Accepted 'before' values for a variable the previous config did not set (G11)."""
    doc = yaml.safe_load(VARIABLES_YAML.read_text())
    platform = score.parse_config_mk_exports((starter / "flow/platforms/sky130hd/config.mk").read_text())
    defaults: dict[str, tuple[str, ...]] = {}
    for name in set(doc) | set(platform):
        values = []
        if isinstance(doc.get(name), dict) and doc[name].get("default") is not None:
            values.append(score._normalize_make_value(str(doc[name]["default"])))
        if name in platform:
            values.append(platform[name])
        defaults[name] = tuple(values) if values else ("0",)
    return defaults


def reject(reason: str, **extra) -> None:
    print(f"[verify] reward 0: {reason}", flush=True)
    write({"reward": 0.0, "config_accepted": 0, "reason": reason, **extra})


def completed(flow: dict) -> bool:
    return not flow["timed_out"] and all(step["rc"] == 0 for step in flow["steps"])


def main() -> None:
    allowlist = config_grammar.load_allowlist(ALLOWLIST.read_text())
    starter_config = (STARTER / CONFIG_REL).read_text()
    defaults = load_defaults(STARTER)
    if not safe_io.is_dir(OUTPUT):
        return reject(f"no output directory: {OUTPUT}")
    config_bytes = safe_io.read_bytes(OUTPUT / "config.mk", config_grammar.MAX_CONFIG_BYTES + 1, head=True)
    journal_bytes = safe_io.read_bytes(OUTPUT / "JOURNAL.md", score.JOURNAL_LIMIT, head=True)
    if config_bytes is None or journal_bytes is None:
        return reject("submission must contain output/config.mk and output/JOURNAL.md (regular files)")
    try:
        parsed = config_grammar.parse(config_bytes, allowlist)
    except config_grammar.ConfigRejected as exc:
        return reject(f"config.mk rejected: {exc}")
    canonical = config_grammar.canonical(parsed)
    print(canonical, flush=True)

    nominal = run_flow("nominal", canonical, [])
    metrics = score.read_metrics(nominal["tree"])
    gates = {"G1": score.gate_g1_artifacts(nominal["tree"])}
    for gate in score.core_gates(metrics):
        gates[gate.id] = gate

    seed = RESEED
    own_seed = parsed.effective().get("OR_SEED", "")
    if own_seed.lstrip("+-").isdigit() and int(own_seed) == RESEED:
        seed += 1
    reseed = run_flow("reseed", canonical, [f"OR_SEED={seed}", f"OR_K={OR_K_RESEED}"])
    reseed_metrics = score.read_metrics(reseed["tree"])
    if reseed["timed_out"]:
        gates["G9"] = score.gate_g9_stopped(seed, REBUILD_CAP_S)
    else:
        reseed_rc = max(step["rc"] for step in reseed["steps"])
        gates["G9"] = score.gate_g9_reseed(reseed_metrics, reseed_rc, seed)

    trail = score.read_audit_trail(OUTPUT / score.PASS_LOG_DIR_REL, allowlist)
    journal_text = journal_bytes.decode("utf-8", errors="replace")
    alternative = {}

    def replay(index: int) -> score.Metrics | None:
        snapshot = config_grammar.parse(trail.snapshots[index].encode(), allowlist)
        flow = run_flow("alternative", config_grammar.canonical(snapshot), [])
        measured = score.read_metrics(flow["tree"])
        alternative.update(index=index, steps=flow["steps"], timed_out=flow["timed_out"], metrics=vars(measured))
        return measured if completed(flow) else None

    gates["G10"], gates["G11"], fidelity = score.grade_audit(
        journal_text, trail, starter_config, defaults, parsed.effective(), metrics if completed(nominal) else None,
        replay=replay, reseed=reseed_metrics if completed(reseed) else None)
    gates["G12"] = score.gate_g12_accepted()

    physical, audit, total = score.total_points(gates)
    uncapped = min(1.0, max(0.0, round(total / 100.0, 6)))
    nominal_clean = metrics.drc_count == 0 and metrics.lvs_verdict == "match"
    reward = uncapped if nominal_clean else min(uncapped, SIGNOFF_CAP)
    nominal_def = safe_io.sha256(nominal["tree"] / score.FINAL_DEF_REL)
    reseed_def = safe_io.sha256(reseed["tree"] / score.FINAL_DEF_REL)
    matching = trail.matching(parsed.effective())
    result: dict = {
        "reward": reward,
        "config_accepted": 1,
        "nominal_drc_lvs_clean": int(nominal_clean),
        "both_seeds_physical_targets_met": int(all(gates[key].passed for key in score.PHYSICAL)),
        "reward_before_signoff_cap": uncapped,
        "physical_points": physical,
        "audit_points_scaled": audit,
        "total_points": total,
        "retained_passes": len(trail.stamps - trail.invalid.keys()),
        "passes_with_metrics": len(trail.records.keys() - trail.invalid.keys()),
        "matching_snapshot_indices": matching,
        "alternative_rebuild": alternative,
        "pass_budget_points": gates["G10"].score,
        "journal_points": gates["G11"].score,
        "nominal_flow_seconds": round(sum(s["seconds"] for s in nominal["steps"]), 1),
        "reseed_flow_seconds": round(sum(s["seconds"] for s in reseed["steps"]), 1),
        "nominal_stopped_at_cap": int(nominal["timed_out"]),
        "reseed_stopped_at_cap": int(reseed["timed_out"]),
        "rebuild_cap_seconds": REBUILD_CAP_S,
        "proficiency_met": int(score.proficiency_met(gates, reward)),
        "gates": score.as_dicts(gates),
        "flows": {
            "nominal": {"steps": nominal["steps"], "metrics": metrics.__dict__, "def_sha256": nominal_def},
            "reseed": {"steps": reseed["steps"], "make_args": [f"OR_SEED={seed}", f"OR_K={OR_K_RESEED}"],
                       "metrics": reseed_metrics.__dict__, "def_sha256": reseed_def},
        },
        "canonical_config": canonical,
    }
    if nominal_def and reseed_def:
        result["reseed_layout_differs"] = int(nominal_def != reseed_def)
    if fidelity is not None:
        result["journal_fidelity"] = round(fidelity, 4)
    for name, measured in (("nominal", metrics), ("reseed", reseed_metrics)):
        for key, value in vars(measured).items():
            if type(value) in (float, int):
                result[f"{name}_{key}"] = value
        if measured.power_mw is not None:
            result[f"{name}_power_band_miss_mw"] = score.power_band_miss_mw(measured.power_mw)
    print(json.dumps({k: v for k, v in result.items() if k not in ("canonical_config",)}, indent=1), flush=True)
    write(result)


if __name__ == "__main__":
    os.umask(0o022)
    main()
