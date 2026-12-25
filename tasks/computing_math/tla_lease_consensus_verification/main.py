"""ALE task implementation for computing_math/tla_lease_consensus_verification."""

from __future__ import annotations

import json
import logging
import math
import os
import shlex
import uuid
from dataclasses import dataclass
from pathlib import Path

import cua_bench as cb

from tasks.common_setup import BaseTaskSetup
from tasks.linux_runtime import LinuxTaskConfig

logger = logging.getLogger(__name__)

DOMAIN_NAME = "computing_math"
TASK_NAME = "tla_lease_consensus_verification"
VARIANTS = ["base"]

# Pinned SHA256 of official TLA+ Tools 2.19 (tla2tools.jar, MIT license)
TLA2TOOLS_SHA256 = "936a262061c914694dfd669a543be24573c45d5aa0ff20a8b96b23d01e050e88"

SCRIPTS_DIR = Path(__file__).resolve().parent / "scripts"
_GATE_FIELDS = {
    "g1_traces": "gate1_traces",
    "g2_fixed_tla": "gate2_fixed_tla",
    "g3a_tlaps_proof": "gate3a_tlaps_proof",
    "g3b_tla_indinv": "gate3b_tla_indinv",
    "g4a_impl_sim": "gate4a_impl_sim",
    "g4b_refinement": "gate4b_refinement",
}


class _LeaseConsensusSetup(BaseTaskSetup):
    """Ensure clean output dir, visible inputs staged, and reference strictly hidden."""

    async def setup(self, task_cfg, session: cb.DesktopSession) -> None:
        meta = task_cfg.metadata
        input_dir = meta["input_dir"]
        software_dir = meta["software_dir"]
        output_dir = meta["remote_output_dir"]
        reference_dir = meta["reference_dir"]

        if not await session.directory_exists(input_dir):
            raise RuntimeError(f"Required input directory missing: {input_dir}")
        if not await session.directory_exists(software_dir):
            raise RuntimeError(f"Required software directory missing: {software_dir}")

        await session.run_command(
            f"rm -rf {shlex.quote(output_dir)} {shlex.quote(reference_dir)} && "
            f"mkdir -p {shlex.quote(output_dir)}",
            check=True,
        )

        if await session.directory_exists(reference_dir):
            raise RuntimeError(
                f"Reference directory must be hidden during start(): {reference_dir}"
            )


_setup = _LeaseConsensusSetup()


@dataclass
class LeaseConsensusConfig(LinuxTaskConfig):
    DOMAIN_NAME: str = DOMAIN_NAME
    TASK_NAME: str = TASK_NAME
    VARIANT_NAME: str = "base"

    def __init__(self, *, VARIANT_NAME: str = "base", REMOTE_OUTPUT_DIR: str = ""):
        super().__init__(
            DOMAIN_NAME=DOMAIN_NAME,
            TASK_NAME=TASK_NAME,
            VARIANT_NAME=VARIANT_NAME,
            OS_TYPE="linux",
            REMOTE_OUTPUT_DIR=REMOTE_OUTPUT_DIR or os.environ.get("REMOTE_OUTPUT_DIR", "output"),
        )

    @property
    def rfc_path(self) -> str:
        return f"{self.input_dir}/RFC_LeaseRaftF.md"

    @property
    def buggy_tla_path(self) -> str:
        return f"{self.input_dir}/spec/LeaseRaftF_buggy.tla"

    @property
    def buggy_cfg_path(self) -> str:
        return f"{self.input_dir}/spec/LeaseRaftF_buggy.cfg"

    @property
    def param_spec_path(self) -> str:
        return f"{self.input_dir}/proof_interface/LeaseRaftF_ParamSpec.tla"

    @property
    def abs_spec_path(self) -> str:
        return f"{self.input_dir}/proof_interface/LeaseRaftF_Abs.tla"

    @property
    def buggy_impl_path(self) -> str:
        return f"{self.input_dir}/impl/leaseraft_node.py"

    @property
    def smoke_harness_path(self) -> str:
        return f"{self.input_dir}/impl/sim_harness.py"

    @property
    def tlc_wrapper(self) -> str:
        return f"{self.software_dir}/run_tlc.sh"

    @property
    def tlapm_wrapper(self) -> str:
        return f"{self.software_dir}/run_tlapm.sh"

    @property
    def python_wrapper(self) -> str:
        return f"{self.software_dir}/python_with_task_deps.sh"

    @property
    def eval_assets_dir(self) -> str:
        return f"{self.reference_dir}/eval_assets"

    @property
    def task_description(self) -> str:
        return f"""\
You are working on a Linux workstation.

## Your Task
Complete the end-to-end formal verification, parametric unbounded-time TLAPS 1.5.0 machine-checked proof, and implementation refinement workflow for **LeaseRaft-F** according to `{self.rfc_path}`:
1. Diagnose the 6 required defect classes across all 5 safety/action properties in `{self.buggy_tla_path}` (Section 5.1 of the RFC; additional distinct verified traces are also accepted) and write machine-checkable counterexample traces under `{self.remote_output_dir}/bug_report.json` and `{self.remote_output_dir}/traces/`.
2. Repair the TLA+ specification at `{self.remote_output_dir}/spec/LeaseRaftF_fixed.tla` and `{self.remote_output_dir}/spec/LeaseRaftF_fixed.cfg` while preserving the complete variable/action interface and functional liveness.
3. Produce a complete machine-checked TLAPS 1.5.0 proof at `{self.remote_output_dir}/proof/LeaseRaftF_Proof.tla` (optionally decomposed across helper `.tla` modules in `{self.remote_output_dir}/proof/`) proving `SafetyTheorem`, `RefinementTheorem`, and `LivenessTheorem` against `{self.param_spec_path}` and `{self.abs_spec_path}` with zero omitted steps or extra axioms, together with a TLA+ inductive invariant module at `{self.remote_output_dir}/proof/LeaseRaftF_IndInv.tla`.
4. Repair the executable Python implementation at `{self.remote_output_dir}/impl/leaseraft_node.py` and provide the refinement mapping at `{self.remote_output_dir}/refinement_map.json`.

## Visible Inputs
- Authoritative RFC: `{self.rfc_path}`
- Buggy TLA+ spec & cfg: `{self.buggy_tla_path}`, `{self.buggy_cfg_path}`
- Immutable parametric TLA+ spec & abstract target: `{self.param_spec_path}`, `{self.abs_spec_path}`
- Prototype Python node & smoke harness: `{self.buggy_impl_path}`, `{self.smoke_harness_path}`

## Staged Tools
- Run TLC: `{self.tlc_wrapper} <tlc_args...>`
- Run TLAPS 1.5.0: `{self.tlapm_wrapper} <tlapm_args...>`
- Run Python with `pytest`: `{self.python_wrapper} <script.py>`

## Rules
- Read `{self.rfc_path}` first and follow every schema and protocol requirement closely.
- Do not modify any files under `{self.input_dir}`.
- Write all deliverable files strictly inside `{self.remote_output_dir}`.
- Work closed-book using only the staged local inputs and tools on this machine.
"""

    def to_metadata(self) -> dict:
        metadata = super().to_metadata()
        metadata.update(
            {
                "rfc_path": self.rfc_path,
                "buggy_tla_path": self.buggy_tla_path,
                "buggy_cfg_path": self.buggy_cfg_path,
                "param_spec_path": self.param_spec_path,
                "abs_spec_path": self.abs_spec_path,
                "buggy_impl_path": self.buggy_impl_path,
                "smoke_harness_path": self.smoke_harness_path,
                "tlc_wrapper": self.tlc_wrapper,
                "tlapm_wrapper": self.tlapm_wrapper,
                "python_wrapper": self.python_wrapper,
                "eval_assets_dir": self.eval_assets_dir,
            }
        )
        return metadata


@cb.tasks_config(split="train")
def load():
    tasks = []
    for variant in VARIANTS:
        cfg = LeaseConsensusConfig(VARIANT_NAME=variant)
        tasks.append(
            cb.Task(
                description=cfg.task_description,
                metadata=cfg.to_metadata(),
                computer={"provider": "computer", "setup_config": {"os_type": "linux"}},
            )
        )
    return tasks


@cb.setup_task(split="train")
async def start(task_cfg, session: cb.DesktopSession):
    await _setup(task_cfg, session)


@cb.evaluate_task(split="train")
async def evaluate(task_cfg, session: cb.DesktopSession):
    """Evaluate agent outputs inside a fresh isolated evaluator-owned temp directory.

    NEVER executes any script from agent-writable `software_dir` or `output_dir`:
    uses trusted immutable system binaries (Java, TLAPS 1.5.0, Python) + SHA256-verified
    `tla2tools.jar` staged from `reference/eval_assets/`.
    """
    meta = task_cfg.metadata
    output_dir = meta["remote_output_dir"]
    eval_assets_dir = meta["eval_assets_dir"]

    if not await session.directory_exists(eval_assets_dir):
        raise RuntimeError(f"Missing private evaluation assets directory: {eval_assets_dir}")

    if not await session.directory_exists(output_dir):
        logger.info("Output directory missing at %s; returning 0.0", output_dir)
        return [0.0]

    eval_tmp = f"/tmp/_ale_eval_{uuid.uuid4().hex}"
    scorer_src = (SCRIPTS_DIR / "score_outputs.py").read_text(encoding="utf-8")
    runner_src = (
        "import hashlib, json, os, shutil, sys\n"
        "from pathlib import Path\n"
        f"EXPECTED_TLA_SHA256 = {TLA2TOOLS_SHA256!r}\n"
        f"GATE_FIELDS = {_GATE_FIELDS!r}\n"
        "eval_dir = Path(__file__).resolve().parent\n"
        "sys.path.insert(0, str(eval_dir))\n"
        "import score_outputs\n"
        "assets = Path(sys.argv[2])\n"
        "tla_jar = assets / 'tla2tools.jar'\n"
        "if not tla_jar.is_file():\n"
        "    raise RuntimeError(f'Missing immutable tla2tools.jar in {assets}')\n"
        "digest = hashlib.sha256(tla_jar.read_bytes()).hexdigest()\n"
        "if digest != EXPECTED_TLA_SHA256:\n"
        "    raise RuntimeError(f'tla2tools.jar SHA256 mismatch: {digest}')\n"
        "java_bin = os.environ.get('ALE_JAVA_BIN') or ('/usr/bin/java' if Path('/usr/bin/java').is_file() else (shutil.which('java') or ''))\n"
        "if not java_bin or not Path(java_bin).is_file():\n"
        "    raise RuntimeError(f'Java runtime not found: {java_bin!r}')\n"
        "tlapm_bin = os.environ.get('ALE_TLAPM_BIN') or ''\n"
        "if not tlapm_bin:\n"
        "    for cand in ('/opt/tlaps/bin/tlapm', '/usr/local/bin/tlapm', '/usr/bin/tlapm'):\n"
        "        if Path(cand).is_file():\n"
        "            tlapm_bin = cand\n"
        "            break\n"
        "if not tlapm_bin or not Path(tlapm_bin).is_file():\n"
        "    raise RuntimeError(f'Immutable TLAPS tlapm binary not found: {tlapm_bin!r}')\n"
        "tlaps_lib = os.environ.get('ALE_TLAPS_LIB') or str(Path(tlapm_bin).resolve().parent.parent / 'lib' / 'tlaps')\n"
        "if not (Path(tlaps_lib) / 'TLAPS.tla').is_file():\n"
        "    raise RuntimeError(f'Immutable TLAPS stdlib missing TLAPS.tla: {tlaps_lib!r}')\n"
        "rep = score_outputs.evaluate_submission_dir(\n"
        "    Path(sys.argv[1]), assets,\n"
        "    java_bin=java_bin, tla_jar=str(tla_jar), python_bin=sys.executable,\n"
        "    tlapm_bin=tlapm_bin, tlaps_lib=tlaps_lib,\n"
        ")\n"
        "payload = {\n"
        "    'score': rep.score,\n"
        "    'gates': {key: getattr(rep, attr) for key, attr in GATE_FIELDS.items()},\n"
        "    'details': rep.details,\n"
        "}\n"
        "try:\n"
        "    result = json.dumps(payload, allow_nan=False)\n"
        "except (TypeError, ValueError, RecursionError):\n"
        "    payload['details'] = {'error': 'invalid_diagnostics'}\n"
        "    result = json.dumps(payload, allow_nan=False)\n"
        "print(result)\n"
    )

    try:
        await session.run_command(f"mkdir -p {shlex.quote(eval_tmp)}", check=True)
        await session.write_bytes(f"{eval_tmp}/score_outputs.py", scorer_src.encode("utf-8"))
        await session.write_bytes(f"{eval_tmp}/_run_eval.py", runner_src.encode("utf-8"))

        # Resolve immutable Python strictly from trusted system paths (never agent-writable scripts)
        cmd = (
            'PY_BIN="${ALE_PYTHON_BIN:-${ALE_PYTHON_Z3:-}}" && '
            'if [ -z "$PY_BIN" ]; then '
            "  for cand in /opt/ale_eval_venv/bin/python /usr/local/bin/python3 /usr/bin/python3; do "
            '    if [ -x "$cand" ]; then PY_BIN="$cand"; break; fi; '
            "  done; "
            "fi && "
            '[ -n "$PY_BIN" ] && '
            f'"$PY_BIN" -I {shlex.quote(eval_tmp + "/_run_eval.py")} '
            f"{shlex.quote(output_dir)} {shlex.quote(eval_assets_dir)}"
        )
        res = await session.run_command(cmd, check=False)
        if isinstance(res, dict):
            stdout = res.get("stdout")
            stderr = res.get("stderr", "")
            rc = res.get("return_code", res.get("returncode"))
        elif isinstance(res, str):
            stdout, stderr, rc = res, "", 0
        else:
            stdout = getattr(res, "stdout", None)
            stderr = getattr(res, "stderr", "")
            rc = getattr(res, "returncode", getattr(res, "return_code", None))
        if type(rc) is not int or rc != 0:
            raise RuntimeError(f"Evaluator subprocess failed (rc={rc}): {str(stderr)[:500]}")

        try:
            payload = json.loads(stdout)
            score = payload["score"]
            gates = payload["gates"]
            if (
                type(score) not in (float, int)
                or not math.isfinite(score)
                or not 0 <= score <= 1
                or not isinstance(gates, dict)
                or gates.keys() != _GATE_FIELDS.keys()
                or not all(isinstance(flag, bool) for flag in gates.values())
            ):
                raise ValueError("invalid score or gate results")
        except (KeyError, TypeError, ValueError, RecursionError, OverflowError) as exc:
            raise RuntimeError("Malformed evaluator result") from exc
        logger.info(
            "tla_lease_consensus_verification score=%.4f gates=%s",
            score,
            json.dumps(gates, sort_keys=True),
        )
        return [float(score)]
    finally:
        try:
            await session.run_command(f"rm -rf {shlex.quote(eval_tmp)}", check=False)
        except Exception:
            logger.warning("Failed to clean evaluator directory %s", eval_tmp, exc_info=True)
