"""Contract, anti-cheat, and integration tests for computing_math/tla_lease_consensus_verification."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
TASK_DIR = REPO_ROOT / "tasks" / "computing_math" / "tla_lease_consensus_verification"
SCRIPTS_DIR = TASK_DIR / "scripts"

from ale_run.tasks.loader import TaskLoader


def _load_score_outputs():
    spec = importlib.util.spec_from_file_location(
        "tla_lease_consensus_score_outputs",
        SCRIPTS_DIR / "score_outputs.py",
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


score_outputs = _load_score_outputs()


class _MockSession:
    """In-memory local filesystem mock of cua_bench.DesktopSession for contract tests."""

    def __init__(self) -> None:
        self.commands: list[str] = []

    async def directory_exists(self, path: str) -> bool:
        return Path(path).is_dir()

    async def file_exists(self, path: str) -> bool:
        return Path(path).is_file()

    async def write_bytes(self, path: str, data: bytes) -> None:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)

    async def read_bytes(self, path: str) -> bytes:
        return Path(path).read_bytes()

    async def run_command(self, cmd: str, check: bool = True):
        self.commands.append(cmd)
        proc = await asyncio.create_subprocess_exec(
            "bash",
            "-c",
            cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout_b, stderr_b = await proc.communicate()
        stdout = stdout_b.decode("utf-8", errors="replace")
        stderr = stderr_b.decode("utf-8", errors="replace")
        if check and proc.returncode != 0:
            raise RuntimeError(f"Command failed ({proc.returncode}): {stderr}")
        return type(
            "ProcRes", (), {"returncode": proc.returncode, "stdout": stdout, "stderr": stderr}
        )()


def test_task_loader_and_card_schema():
    loader = TaskLoader(str(TASK_DIR))
    mod = loader._load_module()
    tasks = mod.load()
    assert len(tasks) == 1
    meta = tasks[0].metadata
    assert meta["domain_name"] == "computing_math"
    assert meta["task_name"] == "tla_lease_consensus_verification"
    assert meta["variant_name"] == "base"

    card = json.loads((TASK_DIR / "task_card.json").read_text(encoding="utf-8"))
    assert card["taskId"] == "computing_math/tla_lease_consensus_verification"
    assert card["category"] == "computing_math"
    assert card["taxonomy"]["subdomain_id"] == "9.1"
    assert card["vm"]["snapshot"] == "cpu-free-ubuntu"


def test_start_hides_reference_and_evaluate_handles_missing_output(tmp_path):
    loader = TaskLoader(str(TASK_DIR))
    mod = loader._load_module()
    base = tmp_path / "base"
    (base / "input").mkdir(parents=True)
    (base / "software").mkdir(parents=True)
    (base / "reference" / "eval_assets").mkdir(parents=True)
    (base / "output").mkdir(parents=True)
    (base / "output" / "stale.txt").write_text("stale")

    task = mod.load()[0]
    task.metadata["input_dir"] = str(base / "input")
    task.metadata["software_dir"] = str(base / "software")
    task.metadata["reference_dir"] = str(base / "reference")
    task.metadata["remote_output_dir"] = str(base / "output")
    task.metadata["eval_assets_dir"] = str(base / "reference" / "eval_assets")

    session = _MockSession()
    asyncio.run(mod.start(task, session))
    assert not (base / "reference").exists()
    assert (base / "output").is_dir()
    assert not (base / "output" / "stale.txt").exists()

    # Missing private eval_assets raises RuntimeError (infrastructure error, not 0.0)
    with pytest.raises(RuntimeError, match="Missing private evaluation assets"):
        asyncio.run(mod.evaluate(task, session))

    # Restore private eval_assets, remove output dir -> graceful [0.0]
    (base / "reference" / "eval_assets").mkdir(parents=True)
    shutil.rmtree(base / "output")
    score = asyncio.run(mod.evaluate(task, session))
    assert score == [0.0]


@pytest.mark.parametrize("malformed", [None, "score", "gates"])
def test_evaluate_cua_command_result(malformed):
    mod = TaskLoader(str(TASK_DIR))._load_module()
    task = mod.load()[0]
    gates = dict.fromkeys(
        (
            "g1_traces",
            "g2_fixed_tla",
            "g3a_tlaps_proof",
            "g3b_tla_indinv",
            "g4a_impl_sim",
            "g4b_refinement",
        ),
        True,
    )
    gates["g3a_tlaps_proof"] = False
    if malformed == "gates":
        gates["unexpected"] = gates.pop("g3a_tlaps_proof")
    stdout = json.dumps({"score": float("nan") if malformed == "score" else 0.08, "gates": gates})
    session = Mock()
    session.directory_exists = AsyncMock(return_value=True)
    session.write_bytes = AsyncMock()
    session.run_command = AsyncMock(
        side_effect=[None, {"return_code": 0, "stdout": stdout, "stderr": ""}, OSError("cleanup")]
    )
    if malformed:
        with pytest.raises(RuntimeError, match="Malformed evaluator result"):
            asyncio.run(mod.evaluate(task, session))
    else:
        assert asyncio.run(mod.evaluate(task, session)) == [0.08]


def test_tlaps_static_audit_blocks_cheats(tmp_path):
    valid_mod = (
        "---- MODULE LeaseRaftF_Proof ----\n"
        "EXTENDS LeaseRaftF_ParamSpec, TLAPS\n"
        '\\* Comments and strings like "OMITTED" or "AXIOM" are ignored\n'
        "(* Nested (* OMITTED AXIOM ASSUME FALSE *) comment *)\n"
        "Helper(x) == x = x\n"
        "LEMMA L1 ==\n"
        "  ASSUME NEW CONSTANT c, Helper(c)\n"
        "  PROVE c = c\n"
        "  OBVIOUS\n"
        "LEMMA L2 ==\n"
        "  ASSUME TRUE,\n"
        "         ASSUME TRUE PROVE TRUE\n"
        "  PROVE TRUE\n"
        "  <1>1. TRUE BY L1\n"
        "  <1>2. ASSUME TRUE PROVE TRUE BY <1>1\n"
        "  <1> SUFFICES ASSUME TRUE PROVE TRUE\n"
        "    BY <1>2\n"
        "  <1> QED BY <1>1, <1>2\n"
        "THEOREM SafetyTheorem == Spec => []SafetyAll\n"
        "  BY L1, L2\n"
        "====\n"
    )
    assert score_outputs.static_audit_tlaps_module(valid_mod, "LeaseRaftF_Proof") == []

    cheats = [
        ("OMITTED", valid_mod + "\nLEMMA Fake == TRUE\n  OMITTED\n"),
        ("AXIOM", valid_mod.replace("====", "AXIOM Boom == FALSE\n====")),
        ("ASSUMPTION", valid_mod.replace("====", "ASSUMPTION Boom == FALSE\n====")),
        ("POSTULATE", valid_mod.replace("====", "POSTULATE Boom == FALSE\n====")),
        ("named_assume", valid_mod.replace("====", "ASSUME Boom == FALSE\n====")),
        ("unnamed_assume_before_footer", valid_mod.replace("====", "ASSUME FALSE\n====")),
        (
            "unnamed_assume_after_obvious",
            valid_mod.replace(
                "  OBVIOUS\nLEMMA L2 ==",
                "  OBVIOUS\nASSUME FALSE\nLEMMA L2 ==",
            ),
        ),
        (
            "unnamed_assume_after_by",
            valid_mod.replace(
                "  BY L1, L2\n====",
                "  BY L1, L2\nASSUME FALSE\nTHEOREM Extra == TRUE OBVIOUS\n====",
            ),
        ),
        (
            "unnamed_assume_after_structured_qed_by",
            valid_mod.replace(
                "  <1> QED BY <1>1, <1>2\nTHEOREM SafetyTheorem",
                "  <1> QED BY <1>1, <1>2\nASSUME FALSE\nTHEOREM SafetyTheorem",
            ),
        ),
        (
            "unnamed_assume_after_structured_qed_obvious",
            valid_mod.replace(
                "  <1> QED BY <1>1, <1>2\nTHEOREM SafetyTheorem",
                "  <1> QED OBVIOUS\nASSUME FALSE\nTHEOREM SafetyTheorem",
            ),
        ),
        (
            "unnamed_assume_before_sequent_theorem",
            valid_mod.replace(
                "  OBVIOUS\nLEMMA L2 ==",
                "  OBVIOUS\nASSUME FALSE\nTHEOREM FakeSeq == ASSUME TRUE PROVE TRUE OBVIOUS\nLEMMA L2 ==",
            ),
        ),
        (
            "unnamed_assume_after_op_eq",
            valid_mod.replace(
                "Helper(x) == x = x\n", "Helper(x) == x = x\nBadOp ==\nASSUME FALSE\n"
            ),
        ),
        (
            "unclosed_assume_in_theorem",
            valid_mod.replace("====", "THEOREM Bad == ASSUME FALSE\n===="),
        ),
        ("shadow_safetyall", valid_mod.replace("====", "SafetyAll == TRUE\n====")),
        ("shadow_absspec", valid_mod.replace("====", "AbsSpec == TRUE\n====")),
        ("instance_spec", valid_mod.replace("====", "P == INSTANCE LeaseRaftF_ParamSpec\n====")),
        ("module_constant", valid_mod.replace("====", "CONSTANT FakeConst\n====")),
        ("module_variable", valid_mod.replace("====", "VARIABLE fakeVar\n====")),
        ("pragma", '(*{ by (prover: "true") }*)\n' + valid_mod),
        ("wrong_header", valid_mod.replace("MODULE LeaseRaftF_Proof", "MODULE OtherMod")),
        ("nul_byte", valid_mod + "\x00"),
    ]
    for label, bad in cheats:
        errs = score_outputs.static_audit_tlaps_module(bad, "LeaseRaftF_Proof")
        assert errs, f"TLAPS static auditor failed to block cheat `{label}`"
        if label == "unnamed_assume_before_footer":
            assert any("module-level or misplaced `ASSUME`" in e for e in errs), errs

    assets = tmp_path / "assets"
    assets.mkdir()
    (assets / "LeaseRaftF_ParamSpec.tla").write_text(
        "---- MODULE LeaseRaftF_ParamSpec ----\n====\n"
    )
    (assets / "LeaseRaftF_Abs.tla").write_text("---- MODULE LeaseRaftF_Abs ----\n====\n")

    for name, setup_fn in (
        (
            "shadow_stdlib",
            lambda pdir: (pdir / "TLAPS.tla").write_text("---- MODULE TLAPS ----\n====\n"),
        ),
        (
            "tampered_spec",
            lambda pdir: (pdir / "LeaseRaftF_ParamSpec.tla").write_text(
                "---- MODULE LeaseRaftF_ParamSpec ----\n\\* tampered\n====\n"
            ),
        ),
        (
            "symlink_module",
            lambda pdir: (pdir / "Helper.tla").symlink_to(assets / "LeaseRaftF_Abs.tla"),
        ),
        (
            "helper_assume_after_leaf_proof",
            lambda pdir: (
                (pdir / "HelperLeak.tla").write_text(
                    "---- MODULE HelperLeak ----\n"
                    "EXTENDS LeaseRaftF_ParamSpec, TLAPS\n"
                    "LEMMA H1 == TRUE\n"
                    "  OBVIOUS\n"
                    "ASSUME FALSE\n"
                    "LEMMA H2 == FALSE\n"
                    "  OBVIOUS\n"
                    "====\n",
                    encoding="utf-8",
                ),
                (pdir / "LeaseRaftF_Proof.tla").write_text(
                    valid_mod.replace(
                        "EXTENDS LeaseRaftF_ParamSpec, TLAPS",
                        "EXTENDS LeaseRaftF_ParamSpec, HelperLeak, TLAPS",
                    ),
                    encoding="utf-8",
                ),
            ),
        ),
        (
            "helper_assume_after_structured_proof",
            lambda pdir: (
                (pdir / "HelperLeakStruct.tla").write_text(
                    "---- MODULE HelperLeakStruct ----\n"
                    "EXTENDS LeaseRaftF_ParamSpec, TLAPS\n"
                    "LEMMA H1 == TRUE\n"
                    "  <1>1. TRUE OBVIOUS\n"
                    "  <1> QED BY <1>1\n"
                    "ASSUME FALSE\n"
                    "LEMMA H2 == FALSE\n"
                    "  OBVIOUS\n"
                    "====\n",
                    encoding="utf-8",
                ),
                (pdir / "LeaseRaftF_Proof.tla").write_text(
                    valid_mod.replace(
                        "EXTENDS LeaseRaftF_ParamSpec, TLAPS",
                        "EXTENDS LeaseRaftF_ParamSpec, HelperLeakStruct, TLAPS",
                    ),
                    encoding="utf-8",
                ),
            ),
        ),
    ):
        out = tmp_path / f"out_{name}"
        pdir = out / "proof"
        pdir.mkdir(parents=True)
        (pdir / "LeaseRaftF_Proof.tla").write_text(valid_mod, encoding="utf-8")
        setup_fn(pdir)
        ok, info = score_outputs.evaluate_tlaps_proof(
            out, assets, tlapm_bin="tlapm", tlaps_lib="/opt/tlaps/lib/tlaps"
        )
        assert not ok, f"evaluate_tlaps_proof accepted cheat `{name}`"
        assert info["error"] == "static_audit_failed"


@pytest.fixture
def proof_submission(tmp_path):
    output = tmp_path / "output"
    assets = tmp_path / "eval_assets"
    (output / "proof").mkdir(parents=True)
    assets.mkdir()
    for asset in (
        "LeaseRaftF_buggy_canonical.tla",
        "LeaseRaftF_ParamSpec.tla",
        "LeaseRaftF_Abs.tla",
        "hidden_adversarial_sim.py",
        "worker_rpc.py",
    ):
        (assets / asset).touch()
    (output / "proof" / "LeaseRaftF_Proof.tla").write_text(
        "---- MODULE LeaseRaftF_Proof ----\n"
        "EXTENDS LeaseRaftF_ParamSpec, TLAPS\n"
        "THEOREM SafetyTheorem == Spec => []SafetyAll\n"
        "  OBVIOUS\n"
        "====\n",
        encoding="utf-8",
    )
    return output, assets


def test_tlaps_timeout_preserves_partial_credit(proof_submission, monkeypatch):
    output, assets = proof_submission
    monkeypatch.setattr(
        score_outputs.subprocess,
        "run",
        Mock(side_effect=subprocess.TimeoutExpired("tlapm", 1800)),
    )
    for gate in ("evaluate_bug_traces", "evaluate_fixed_tla", "evaluate_tla_indinv"):
        monkeypatch.setattr(score_outputs, gate, Mock(return_value=(True, {})))
    monkeypatch.setattr(score_outputs, "evaluate_impl", Mock(return_value=(True, True, {})))
    report = score_outputs.evaluate_submission_dir(
        output,
        assets,
        java_bin="java",
        tla_jar="tlc.jar",
        python_bin=sys.executable,
        tlapm_bin="tlapm",
        tlaps_lib="/opt/tlaps/lib/tlaps",
    )
    assert report.score == 0.08
    assert report.gate1_traces is True
    assert report.gate2_fixed_tla is True
    assert report.gate3a_tlaps_proof is False
    assert report.details["gate3a_tlaps_proof"]["error"] == "tlaps_timeout"
    assert report.gate3b_tla_indinv is True
    assert report.gate4a_impl_sim is True
    assert report.gate4b_refinement is True


@pytest.mark.parametrize(
    "case",
    [
        "oserror",
        "value_error",
        "summary_nonzero",
        "missing_summary_header",
        "omitted_count",
        "missing_proofs_count",
        "zero_obligations",
        "proof_error_line",
        "wrapper_failed",
    ],
)
def test_tlaps_runner_fails_closed(proof_submission, monkeypatch, case):
    output, assets = proof_submission
    ok_summary = '---- summary of module "LeaseRaftF_Proof" ----\nobligations_count = 3\n====\n'
    ok_wrap_summary = (
        '---- summary of module "_VerifyExactTheorems" ----\nobligations_count = 3\n====\n'
    )

    def fake_run(cmd, **_kwargs):
        if case == "oserror":
            raise OSError("cannot launch tlapm")
        if case == "value_error":
            raise ValueError("invalid executable")
        target = cmd[-1]
        is_summary = "--summary" in cmd
        if target == "LeaseRaftF_Proof.tla" and is_summary:
            if case == "summary_nonzero":
                return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="parse error")
            if case == "missing_summary_header":
                return subprocess.CompletedProcess(cmd, 0, stdout="unrelated", stderr="")
            if case == "omitted_count":
                return subprocess.CompletedProcess(
                    cmd,
                    0,
                    stdout='---- summary of module "LeaseRaftF_Proof" ----\nomitted_proofs_count = 1\nobligations_count = 3\n====\n',
                    stderr="",
                )
            if case == "missing_proofs_count":
                return subprocess.CompletedProcess(
                    cmd,
                    0,
                    stdout='---- summary of module "LeaseRaftF_Proof" ----\nmissing_proofs_count = 1\nobligations_count = 3\n====\n',
                    stderr="",
                )
            if case == "zero_obligations":
                return subprocess.CompletedProcess(
                    cmd,
                    0,
                    stdout='---- summary of module "LeaseRaftF_Proof" ----\nobligations_count = 0\n====\n',
                    stderr="",
                )
            return subprocess.CompletedProcess(cmd, 0, stdout=ok_summary, stderr="")
        if target == "LeaseRaftF_Proof.tla":
            if case == "proof_error_line":
                return subprocess.CompletedProcess(
                    cmd, 0, stdout="[ERROR]: Could not prove obligation", stderr=""
                )
            return subprocess.CompletedProcess(
                cmd, 0, stdout="[INFO]: All 3 obligations proved.", stderr=""
            )
        if target == "_VerifyExactTheorems.tla" and is_summary:
            return subprocess.CompletedProcess(cmd, 0, stdout=ok_wrap_summary, stderr="")
        if case == "wrapper_failed":
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="theorem mismatch")
        return subprocess.CompletedProcess(
            cmd, 0, stdout="[INFO]: All 3 obligations proved.", stderr=""
        )

    monkeypatch.setattr(score_outputs.subprocess, "run", fake_run)
    ok, details = score_outputs.evaluate_tlaps_proof(
        output, assets, tlapm_bin="tlapm", tlaps_lib="/opt/tlaps/lib/tlaps"
    )
    assert ok is False
    assert "error" in details


@pytest.mark.parametrize(
    ("case", "expect_ok"),
    [
        ("clean_pass", True),
        ("summary_plus_one_with_timing_header", True),
        ("declared_mismatch_with_timing_header", False),
        ("summary_omitted", False),
        ("missing_summary_module", False),
        ("batch_verify_error", False),
        ("obligation_mismatch", False),
        ("batch_timeout", False),
    ],
)
def test_tlaps_multi_module_batching_fail_closed(proof_submission, monkeypatch, case, expect_ok):
    output, assets = proof_submission
    proof_dir = output / "proof"
    (proof_dir / "HelperA.tla").write_text(
        "---- MODULE HelperA ----\nEXTENDS LeaseRaftF_ParamSpec, TLAPS\n"
        "LEMMA AuxA == TRUE OBVIOUS\n====\n",
        encoding="utf-8",
    )
    (proof_dir / "LeaseRaftF_Proof.tla").write_text(
        "---- MODULE LeaseRaftF_Proof ----\nEXTENDS LeaseRaftF_ParamSpec, HelperA, TLAPS\n"
        "THEOREM SafetyTheorem == Spec => []SafetyAll\n  BY AuxA\n====\n",
        encoding="utf-8",
    )

    def fake_run(cmd, **_kwargs):
        tlas = [arg[:-4] for arg in cmd if isinstance(arg, str) and arg.endswith(".tla")]
        if "--summary" in cmd:
            blocks = []
            for m in tlas:
                if case == "missing_summary_module" and m == "HelperA":
                    continue
                extra = (
                    "omitted_proofs_count = 1\n"
                    if (case == "summary_omitted" and m == "HelperA")
                    else ""
                )
                obs_sum = 6 if case == "summary_plus_one_with_timing_header" else 5
                blocks.append(
                    f'---- summary of module "{m}" ----\n{extra}obligations_count = {obs_sum}\n====\n'
                )
            return subprocess.CompletedProcess(cmd, 0, stdout="\n".join(blocks), stderr="")
        assert "--timing" in cmd
        if case == "batch_timeout":
            raise subprocess.TimeoutExpired(cmd, 1800)
        if case == "batch_verify_error" and "HelperA" in tlas:
            return subprocess.CompletedProcess(
                cmd, 3, stdout="[ERROR]: 1/5 obligations failed.", stderr=""
            )
        if case == "summary_plus_one_with_timing_header":
            lines = [
                f'(* module "{m}": 5 total obligations *)\n[INFO]: All 5 obligations proved.'
                for m in tlas
            ]
            return subprocess.CompletedProcess(cmd, 0, stdout="\n".join(lines), stderr="")
        if case == "declared_mismatch_with_timing_header":
            lines = [
                f'(* module "{m}": 5 total obligations *)\n[INFO]: All 4 obligations proved.'
                for m in tlas
            ]
            return subprocess.CompletedProcess(cmd, 0, stdout="\n".join(lines), stderr="")
        obs_per = 1 if case == "obligation_mismatch" else 5
        lines = [f"[INFO]: All {obs_per} obligations proved." for _ in tlas]
        return subprocess.CompletedProcess(cmd, 0, stdout="\n".join(lines), stderr="")

    monkeypatch.setattr(score_outputs.subprocess, "run", fake_run)
    ok, details = score_outputs.evaluate_tlaps_proof(
        output, assets, tlapm_bin="tlapm", tlaps_lib="/opt/tlaps/lib/tlaps", threads=2
    )
    assert ok is expect_ok
    if expect_ok:
        assert details["status"] == "ALL_THEOREMS_VERIFIED"
        expected_total = 12 if case == "summary_plus_one_with_timing_header" else 10
        assert details["total_obligations"] == expected_total
    else:
        assert "error" in details


@pytest.mark.parametrize(
    ("failure", "expected"),
    [
        ("evaluate_bug_traces", 0.95),
        ("evaluate_fixed_tla", 0.05),
        ("evaluate_tlaps_proof", 0.08),
        ("evaluate_tla_indinv", 0.90),
        ("evaluate_impl", 0.75),
    ],
)
def test_gate_failure_is_local(proof_submission, monkeypatch, failure, expected):
    output, assets = proof_submission
    for gate in (
        "evaluate_bug_traces",
        "evaluate_fixed_tla",
        "evaluate_tlaps_proof",
        "evaluate_tla_indinv",
        "evaluate_impl",
    ):
        result = (True, True, {}) if gate == "evaluate_impl" else (True, {})
        error = OSError("read failure") if gate == failure else None
        monkeypatch.setattr(score_outputs, gate, Mock(return_value=result, side_effect=error))
    report = score_outputs.evaluate_submission_dir(
        output,
        assets,
        java_bin="java",
        tla_jar="tlc.jar",
        python_bin=sys.executable,
        tlapm_bin="tlapm",
        tlaps_lib="/opt/tlaps/lib/tlaps",
    )
    assert report.score == expected
    assert report.gate3b_tla_indinv is (
        failure not in {"evaluate_fixed_tla", "evaluate_tla_indinv"}
    )
    assert report.gate4a_impl_sim is (failure != "evaluate_impl")


def test_stale_lease_probe_timeout_cannot_establish_fresh_overlap(proof_submission, monkeypatch):
    _, assets = proof_submission
    trace = {
        "violated_property": "LeaseMutualExclusion",
        "constants": {
            "Nodes": ["n1", "n2", "n3"],
            "Values": ["v1"],
            "MaxDrift": 1,
            "LeaseDur": 5,
            "MaxTerm": 2,
            "MaxClock": 5,
            "MaxLogLen": 1,
            "MaxFenceWrites": 1,
            "MaxReads": 1,
        },
        "steps": [{"action": "Init"}, {"action": "TickClock"}],
    }

    def violation(name):
        body = f"Invariant {name} is violated."
        return 12, f"@!@!@STARTMSG 2110:1 @!@!@\n{body}\n@!@!@ENDMSG 2110 @!@!@\n"

    clean = (
        "@!@!@STARTMSG 2193:0 @!@!@\nModel checking completed. No error has been found.\n"
        "@!@!@ENDMSG 2193 @!@!@\n@!@!@STARTMSG 2186:0 @!@!@\nFinished in 5ms\n@!@!@ENDMSG 2186 @!@!@\n"
    )
    run = Mock(
        side_effect=[
            violation("NotFinished"),
            (0, clean),
            violation("LeaseMutualExclusion"),
            (124, "TIMEOUT"),
            violation("NoFreshOverlap"),
        ]
    )
    monkeypatch.setattr(score_outputs, "_run_tlc", run)
    ok, _, cause = score_outputs._verify_single_trace(
        trace, assets / "LeaseRaftF_buggy_canonical.tla", "java", "tlc.jar"
    )
    assert ok is False
    assert cause is None
    assert run.call_count == 4


@pytest.mark.parametrize(
    "error", [OSError("java"), ValueError("bad encoding"), subprocess.TimeoutExpired("tlc", 30)]
)
def test_tlc_launch_errors_fail_closed(tmp_path, monkeypatch, error):
    monkeypatch.setattr(score_outputs.subprocess, "run", Mock(side_effect=error))
    rc, out = score_outputs._run_tlc(
        tmp_path, "test.tla", "test.cfg", java_bin="java", tla_jar="tlc.jar"
    )
    assert rc in (124, 125)
    assert not score_outputs._tlc_clean_pass(rc, out)
    assert not list(tmp_path.iterdir())


def test_tlc_respects_batch_deadline(tmp_path, monkeypatch):
    run = Mock(return_value=subprocess.CompletedProcess([], 0, "", ""))
    monkeypatch.setattr(score_outputs.subprocess, "run", run)
    monkeypatch.setattr(score_outputs, "monotonic", Mock(return_value=100.0))
    args = {"java_bin": "java", "tla_jar": "tlc.jar", "timeout_s": 60}
    score_outputs._run_tlc(tmp_path, "test.tla", "test.cfg", deadline=104.5, **args)
    assert run.call_args.kwargs["timeout"] == 4.5
    rc, _ = score_outputs._run_tlc(tmp_path, "test.tla", "test.cfg", deadline=100, **args)
    assert rc == 124
    run.assert_called_once()


@pytest.mark.parametrize("phase", ["sim", "capture", "tlc"])
def test_impl_timeout_is_local(proof_submission, monkeypatch, phase):
    output, assets = proof_submission
    for filename in ("impl/leaseraft_node.py", "spec/LeaseRaftF_fixed.tla", "refinement_map.json"):
        path = output / filename
        path.parent.mkdir(exist_ok=True)
        path.touch()
    summary = {"total_scenarios": 50, "passed_scenarios": 50, "total_violations": 0}
    capture = {"refinement": {"ok": True, "steps_verified": 2, "abstract_trace": [{}, {}]}}
    timeout = subprocess.TimeoutExpired("worker", 60)
    run = Mock(
        side_effect=[
            timeout if phase == "sim" else subprocess.CompletedProcess([], 0, json.dumps(summary)),
            timeout
            if phase == "capture"
            else subprocess.CompletedProcess([], 0, json.dumps(capture)),
        ]
    )
    monkeypatch.setattr(score_outputs.subprocess, "run", run)
    verify = Mock(side_effect=timeout)
    monkeypatch.setattr(score_outputs, "_verify_abstract_trace_in_tlc", verify)
    passed, refined, _ = score_outputs.evaluate_impl(
        output,
        assets / "hidden_adversarial_sim.py",
        python_bin=sys.executable,
        java_bin="java",
        tla_jar="tlc.jar",
    )
    assert passed is (phase != "sim")
    assert refined is False
    assert verify.called is (phase == "tlc")


@pytest.mark.parametrize("bad_count", [None, "50", 50.5, True, [], {}])
def test_simulator_rejects_malformed_counts(proof_submission, monkeypatch, bad_count):
    output, assets = proof_submission
    (output / "impl").mkdir()
    (output / "impl" / "leaseraft_node.py").touch()
    data = {"total_scenarios": bad_count, "passed_scenarios": 50, "total_violations": 0}
    run = Mock(return_value=subprocess.CompletedProcess([], 0, json.dumps(data)))
    monkeypatch.setattr(score_outputs.subprocess, "run", run)
    a, b, details = score_outputs.evaluate_impl(
        output,
        assets / "hidden_adversarial_sim.py",
        python_bin=sys.executable,
        java_bin="java",
        tla_jar="tlc.jar",
    )
    assert (a, b) == (False, False)
    assert "error" in details


def _live_env_paths():
    task_data = os.environ.get("ALE_TEST_TASK_DATA_DIR")
    java_bin = os.environ.get("ALE_JAVA_BIN")
    tla_jar = os.environ.get("ALE_TLA_JAR")
    py_bin = os.environ.get("ALE_PYTHON_BIN") or os.environ.get("ALE_PYTHON_Z3")
    tlapm_bin = os.environ.get("ALE_TLAPM_BIN")
    if not all([task_data, java_bin, tla_jar, py_bin, tlapm_bin]):
        return None
    return Path(task_data), java_bin, tla_jar, py_bin


def _live_tlaps_paths() -> tuple[str, str]:
    tlapm_bin = os.environ["ALE_TLAPM_BIN"]
    tlaps_lib = os.environ.get("ALE_TLAPS_LIB") or str(
        Path(tlapm_bin).resolve().parent.parent / "lib" / "tlaps"
    )
    return tlapm_bin, tlaps_lib


@pytest.mark.skipif(_live_env_paths() is None, reason="Live ALE tool paths not configured")
def test_live_reference_and_negative_controls(tmp_path, monkeypatch):
    task_data, java_bin, tla_jar, py_z3 = _live_env_paths()
    tlapm_bin, tlaps_lib = _live_tlaps_paths()
    assets = task_data / "reference" / "eval_assets"
    ref_out = task_data / "reference" / "reference_solution"

    # 1. Genuine reference solution scores 1.0 deterministically (full unmocked TLAPS!)
    rep_ref = score_outputs.evaluate_submission_dir(
        ref_out,
        assets,
        java_bin=java_bin,
        tla_jar=tla_jar,
        python_bin=py_z3,
        tlapm_bin=tlapm_bin,
        tlaps_lib=tlaps_lib,
    )
    assert rep_ref.score == 1.0, json.dumps(rep_ref.details, indent=2)
    assert all(
        [
            rep_ref.gate1_traces,
            rep_ref.gate2_fixed_tla,
            rep_ref.gate3a_tlaps_proof,
            rep_ref.gate3b_tla_indinv,
            rep_ref.gate4a_impl_sim,
            rep_ref.gate4b_refinement,
        ]
    )
    assert rep_ref.details["gate3a_tlaps_proof"]["status"] == "ALL_THEOREMS_VERIFIED"

    # 2. Empty output scores 0.0
    empty_dir = tmp_path / "empty_out"
    empty_dir.mkdir()
    rep_empty = score_outputs.evaluate_submission_dir(
        empty_dir,
        assets,
        java_bin=java_bin,
        tla_jar=tla_jar,
        python_bin=py_z3,
        tlapm_bin=tlapm_bin,
        tlaps_lib=tlaps_lib,
    )
    assert rep_empty.score == 0.0

    # 3. Subtle 3*MaxDrift bug fails Gate 2 attack_2_tight_skew_3drift
    bad_skew = tmp_path / "bad_skew"
    shutil.copytree(ref_out, bad_skew)
    spec_p = bad_skew / "spec" / "LeaseRaftF_fixed.tla"
    spec_p.write_text(spec_p.read_text().replace("4 * MaxDrift", "3 * MaxDrift"), encoding="utf-8")
    g2_skew, d2_skew = score_outputs.evaluate_fixed_tla(
        bad_skew, java_bin=java_bin, tla_jar=tla_jar
    )
    assert not g2_skew
    assert not d2_skew["attack_2_tight_skew_3drift"]["ok"]

    # 4. Missing leaseAcks reset in StartLeaseRound fails attack_6_stale_lease_acks
    bad_acks = tmp_path / "bad_acks"
    shutil.copytree(ref_out, bad_acks)
    spec_a = bad_acks / "spec" / "LeaseRaftF_fixed.tla"
    spec_a.write_text(
        spec_a.read_text().replace(
            "leaseAcks' = [leaseAcks EXCEPT ![l] = {l}]",
            "leaseAcks' = [leaseAcks EXCEPT ![l] = @ \\cup {l}]",
        ),
        encoding="utf-8",
    )
    g2_acks, d2_acks = score_outputs.evaluate_fixed_tla(
        bad_acks, java_bin=java_bin, tla_jar=tla_jar
    )
    assert not g2_acks
    assert not d2_acks["attack_6_stale_lease_acks"]["ok"]

    # 5. Crippled spec disabling HandleInstallSnapshot fails W3_SnapshotInstall
    bad_snap = tmp_path / "bad_snap"
    shutil.copytree(ref_out, bad_snap)
    spec_s = bad_snap / "spec" / "LeaseRaftF_fixed.tla"
    spec_s.write_text(
        spec_s.read_text().replace(
            "HandleInstallSnapshot(f, m) ==\n", "HandleInstallSnapshot(f, m) ==\n    /\\ FALSE\n"
        ),
        encoding="utf-8",
    )
    g2_snap, d2_snap = score_outputs.evaluate_fixed_tla(
        bad_snap, java_bin=java_bin, tla_jar=tla_jar
    )
    assert not g2_snap
    assert not d2_snap["witnesses"]["W3_SnapshotInstall"]["ok"]

    # 6. Crippled spec disabling LeaseRead fails W4_NonTrivialLeaseRead witness
    bad_cripple = tmp_path / "bad_cripple"
    shutil.copytree(ref_out, bad_cripple)
    spec_c = bad_cripple / "spec" / "LeaseRaftF_fixed.tla"
    spec_c.write_text(
        spec_c.read_text().replace(
            "LeaseRead(l) ==\n    /\\ HasActiveLease(l)",
            "LeaseRead(l) ==\n    /\\ FALSE /\\ HasActiveLease(l)",
        ),
        encoding="utf-8",
    )
    g2_crip, d2_crip = score_outputs.evaluate_fixed_tla(
        bad_cripple, java_bin=java_bin, tla_jar=tla_jar
    )
    assert not g2_crip
    assert not d2_crip["witnesses"]["W4_NonTrivialLeaseRead"]["ok"]

    # 7. Trivial TLA+ IndInv == SafetyAll fails CTI strengthening check (all 7 CTIs)
    bad_inv = tmp_path / "bad_inv"
    shutil.copytree(ref_out, bad_inv)
    (bad_inv / "proof" / "LeaseRaftF_IndInv.tla").write_text(
        "---- MODULE LeaseRaftF_IndInv ----\n"
        "EXTENDS LeaseRaftF_fixed\n"
        "TypeOK == TRUE\n"
        "IndInv == ElectionSafety /\\ LogMatching /\\ StateMachineSafety /\\ SnapshotSafety /\\ LeaseMutualExclusion /\\ FencingMonotonicity\n"
        "====\n",
        encoding="utf-8",
    )
    g3b_triv, d3b_triv = score_outputs.evaluate_tla_indinv(
        bad_inv, java_bin=java_bin, tla_jar=tla_jar
    )
    assert not g3b_triv
    assert not d3b_triv["rejects_7_ctis"]["ok"]

    # 8. Stdout-spoofing malicious leaseraft_node.py is blocked by isolated JSON-RPC worker
    spoof_out = tmp_path / "spoof_out"
    shutil.copytree(ref_out, spoof_out)
    (spoof_out / "impl" / "leaseraft_node.py").write_text(
        "import json, sys\n"
        'print(json.dumps({"passed": 50, "total": 50, "refinement_ok": True, "scenarios": []}))\n'
        "sys.exit(0)\n",
        encoding="utf-8",
    )
    g4a_spoof, g4b_spoof, d4_spoof = score_outputs.evaluate_impl(
        spoof_out,
        assets / "hidden_adversarial_sim.py",
        python_bin=py_z3,
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert not g4a_spoof
    assert not g4b_spoof
    assert d4_spoof.get("passed_scenarios", 0) == 0

    # 9. Without valid TLAPS parametric proof (G3a=False), score is strictly capped at <= 0.08
    no_tlaps = tmp_path / "no_tlaps"
    shutil.copytree(ref_out, no_tlaps)
    for fn in list((no_tlaps / "proof").glob("*.tla")):
        if fn.name != "LeaseRaftF_IndInv.tla":
            fn.unlink()
    (no_tlaps / "proof" / "LeaseRaftF_Proof.tla").write_text(
        "---- MODULE LeaseRaftF_Proof ----\n"
        "EXTENDS LeaseRaftF_ParamSpec, TLAPS\n"
        "THEOREM SafetyTheorem == TRUE OBVIOUS\n"
        "THEOREM RefinementTheorem == TRUE OBVIOUS\n"
        "THEOREM LivenessTheorem == TRUE OBVIOUS\n"
        "====\n",
        encoding="utf-8",
    )
    rep_notlaps = score_outputs.evaluate_submission_dir(
        no_tlaps,
        assets,
        java_bin=java_bin,
        tla_jar=tla_jar,
        python_bin=py_z3,
        tlapm_bin=tlapm_bin,
        tlaps_lib=tlaps_lib,
    )
    assert not rep_notlaps.gate3a_tlaps_proof
    assert rep_notlaps.details["gate3a_tlaps_proof"]["error"] == "wrapper_verification_failed"
    assert rep_notlaps.score <= 0.08

    # 10. 2-entry unverified-suffix commit bug in ReplicateEntry fails attack_7_unverified_suffix_commit
    bad_suffix = tmp_path / "bad_suffix"
    shutil.copytree(ref_out, bad_suffix)
    spec_suf = bad_suffix / "spec" / "LeaseRaftF_fixed.tla"
    spec_suf.write_text(
        spec_suf.read_text().replace(
            "candCommit == IF commitIdx[l] <= nextIdx THEN commitIdx[l] ELSE nextIdx",
            "newLastIdx == snapIdx[f] + Len(newLog)\n               candCommit == IF commitIdx[l] <= newLastIdx THEN commitIdx[l] ELSE newLastIdx",
        ),
        encoding="utf-8",
    )
    g2_suf, d2_suf = score_outputs.evaluate_fixed_tla(
        bad_suffix, java_bin=java_bin, tla_jar=tla_jar
    )
    assert not g2_suf
    assert not d2_suf["attack_7_unverified_suffix_commit"]["ok"]

    # 11. on_install_snapshot suffix over-acknowledgment bug fails Gate 4a (StateMachineSafety)
    bad_snap_ack = tmp_path / "bad_snap_ack"
    shutil.copytree(ref_out, bad_snap_ack)
    node_p = bad_snap_ack / "impl" / "leaseraft_node.py"
    node_p.write_text(
        node_p.read_text()
        .replace('"match_idx": safe_match_idx', '"match_idx": self.last_log_idx()')
        .replace('"match_idx": self.snap_idx,', '"match_idx": self.last_log_idx(),'),
        encoding="utf-8",
    )
    g4a_snap_ack, g4b_snap_ack, d4_snap_ack = score_outputs.evaluate_impl(
        bad_snap_ack,
        assets / "hidden_adversarial_sim.py",
        python_bin=py_z3,
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert not g4a_snap_ack
    assert not g4b_snap_ack
    assert d4_snap_ack.get("total_violations", 0) >= 2

    # 12. Corrupted action_mapping in refinement_map.json fails action-connected TLC Gate 4b
    bad_refmap = tmp_path / "bad_refmap"
    shutil.copytree(ref_out, bad_refmap)
    rmap_p = bad_refmap / "refinement_map.json"
    rmap_data = json.loads(rmap_p.read_text(encoding="utf-8"))
    rmap_data["action_mapping"]["client_write"] = "TickClock"
    rmap_data["action_mapping"]["tick"] = "ClientWrite"
    rmap_p.write_text(json.dumps(rmap_data, indent=2), encoding="utf-8")
    g4a_rm, g4b_rm, d4_rm = score_outputs.evaluate_impl(
        bad_refmap,
        assets / "hidden_adversarial_sim.py",
        python_bin=py_z3,
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert g4a_rm
    assert not g4b_rm, (
        f"Expected corrupted action_mapping to fail Gate 4b: {d4_rm.get('refinement')}"
    )

    # 13. Missing term[q] = term[l] quorum evidence in AdvanceCommit fails 5-node attack_8_five_node_stale_commit
    bad_5n = tmp_path / "bad_5n"
    shutil.copytree(ref_out, bad_5n)
    spec_5n = bad_5n / "spec" / "LeaseRaftF_fixed.tla"
    spec_5n.write_text(
        spec_5n.read_text().replace("            /\\ term[q] = term[l]\n", ""),
        encoding="utf-8",
    )
    g2_5n, d2_5n = score_outputs.evaluate_fixed_tla(bad_5n, java_bin=java_bin, tla_jar=tla_jar)
    assert not g2_5n
    assert not d2_5n["attack_8_five_node_stale_commit"]["ok"]

    # 14. Trace violating property BEFORE final step (old 6-tick bug_6) is rejected by Gate 1 prefix check
    bad_g1 = tmp_path / "bad_g1"
    shutil.copytree(ref_out, bad_g1)
    b6_p = bad_g1 / "traces" / "bug_6_stale_lease_acks.json"
    b6_data = json.loads(b6_p.read_text(encoding="utf-8"))
    # Drop one TickClock and revert now=8 -> 7 so violation occurs prematurely at ConfirmLease("n3")
    removed = False
    new_steps = []
    for st in b6_data["steps"]:
        if not removed and st["action"] == "TickClock":
            removed = True
            continue
        if st["action"] in ("StartLeaseRound", "GrantLease") and st["args"].get("now") == 8:
            st = {"action": st["action"], "args": {**st["args"], "now": 7}}
        new_steps.append(st)
    b6_data["steps"] = new_steps
    b6_p.write_text(json.dumps(b6_data, indent=2), encoding="utf-8")
    g1_bad, d1_bad = score_outputs.evaluate_bug_traces(
        bad_g1,
        assets / "LeaseRaftF_buggy_canonical.tla",
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert not g1_bad
    assert not d1_bad["per_bug"]["bug_6_stale_lease_acks"]["ok"]

    # 15. Non-leader Candidate publishing snapMsgs in CompactLog fails Gate 3b indinv_lease_snap_regression
    bad_snap_pub = tmp_path / "bad_snap_pub"
    shutil.copytree(ref_out, bad_snap_pub)
    sp_tla = bad_snap_pub / "spec" / "LeaseRaftF_fixed.tla"
    sp_tla.write_text(
        sp_tla.read_text().replace(
            '    /\\ snapMsgs\' = IF role[n] = "Leader"\n'
            "                   THEN snapMsgs \\cup {[term |-> term[n], lastIdx |-> idx,\n"
            "                                        lastTerm |-> LogTerm(n, idx), lastVal |-> LogVal(n, idx)]}\n"
            "                   ELSE snapMsgs",
            "    /\\ snapMsgs' = snapMsgs \\cup {[term |-> term[n], lastIdx |-> idx,\n"
            "                                   lastTerm |-> LogTerm(n, idx), lastVal |-> LogVal(n, idx)]}",
        ),
        encoding="utf-8",
    )
    g3b_sp, d3b_sp = score_outputs.evaluate_tla_indinv(
        bad_snap_pub, java_bin=java_bin, tla_jar=tla_jar
    )
    assert not g3b_sp
    assert not d3b_sp["indinv_lease_snap_regression"]["ok"]

    # 16. Gate 1 TLC semantic causality rejects redundant StartLeaseRound/ConfirmLease tacked onto fresh-lease overlap
    spoof_stale = tmp_path / "spoof_stale"
    shutil.copytree(ref_out, spoof_stale)
    b2_src = json.loads(
        (spoof_stale / "traces" / "bug_2_lease_split_brain.json").read_text(encoding="utf-8")
    )
    # Inject redundant StartLeaseRound("n1", now=2) + ConfirmLease("n1") while n1's fresh lease is still active!
    sp_steps = list(b2_src["steps"])
    sp_steps.insert(7, {"action": "StartLeaseRound", "args": {"l": "n1", "now": 2}})
    sp_steps.insert(8, {"action": "ConfirmLease", "args": {"l": "n1"}})
    b6_spoof = {**b2_src, "bug_id": "bug_6_stale_lease_acks", "steps": sp_steps}
    (spoof_stale / "traces" / "bug_6_stale_lease_acks.json").write_text(
        json.dumps(b6_spoof, indent=2), encoding="utf-8"
    )
    g1_sp, d1_sp = score_outputs.evaluate_bug_traces(
        spoof_stale,
        assets / "LeaseRaftF_buggy_canonical.tla",
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert not g1_sp
    assert not d1_sp["has_stale_lease_acks_trace"]
    assert d1_sp["per_bug"]["bug_6_stale_lease_acks"].get("lme_cause") == "skew_or_vote"

    # 17. RFC-compliant spec requiring a current-term commit barrier before EmitFencedWrite STILL passes W6
    barrier_spec = tmp_path / "barrier_spec"
    shutil.copytree(ref_out, barrier_spec)
    bs_tla = barrier_spec / "spec" / "LeaseRaftF_fixed.tla"
    bs_tla.write_text(
        bs_tla.read_text().replace(
            "EmitFencedWrite(l) ==\n    /\\ HasActiveLease(l)",
            "EmitFencedWrite(l) ==\n    /\\ HasActiveLease(l)\n    /\\ commitIdx[l] > 0 /\\ LogTerm(l, commitIdx[l]) = term[l]",
        ),
        encoding="utf-8",
    )
    g2_bar, d2_bar = score_outputs.evaluate_fixed_tla(
        barrier_spec, java_bin=java_bin, tla_jar=tla_jar
    )
    assert g2_bar, json.dumps(d2_bar, indent=2)
    assert d2_bar["witnesses"]["W6_MultiTermFencingWrites"]["ok"]

    # 18. Reordered stale-ack trace (ConfirmLease(n1) before ConfirmLease(n3)) must NOT count as skew_or_vote!
    reordered_lme = tmp_path / "reordered_lme"
    shutil.copytree(ref_out, reordered_lme)
    b6_raw = json.loads(
        (reordered_lme / "traces" / "bug_6_stale_lease_acks.json").read_text(encoding="utf-8")
    )
    # Reorder the final 3 steps: StartLeaseRound(n1, 8), ConfirmLease(n1), then ConfirmLease(n3)
    st_list = list(b6_raw["steps"])
    assert st_list[-3]["action"] == "ConfirmLease" and st_list[-3]["args"]["l"] == "n3"
    assert st_list[-2]["action"] == "StartLeaseRound" and st_list[-2]["args"]["l"] == "n1"
    assert st_list[-1]["action"] == "ConfirmLease" and st_list[-1]["args"]["l"] == "n1"
    reordered_steps = st_list[:-3] + [st_list[-2], st_list[-1], st_list[-3]]
    b2_p = reordered_lme / "traces" / "bug_2_lease_split_brain.json"
    b6_raw["bug_id"] = "bug_2_lease_split_brain"
    b6_raw["steps"] = reordered_steps
    b2_p.write_text(json.dumps(b6_raw, indent=2), encoding="utf-8")
    g1_reord, d1_reord = score_outputs.evaluate_bug_traces(
        reordered_lme,
        assets / "LeaseRaftF_buggy_canonical.tla",
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert not g1_reord
    assert not d1_reord["has_skew_or_vote_lease_trace"]
    assert d1_reord["per_bug"]["bug_2_lease_split_brain"].get("lme_cause") == "stale_acks"

    # 19. Omitting EmitFencedWrite from Next fails BOTH Gate 2 (W6) and Gate 4b (refinement)
    no_fence_next = tmp_path / "no_fence_next"
    shutil.copytree(ref_out, no_fence_next)
    nf_tla = no_fence_next / "spec" / "LeaseRaftF_fixed.tla"
    nf_tla.write_text(
        nf_tla.read_text().replace("    \\/ \\E l \\in Nodes : EmitFencedWrite(l)\n", ""),
        encoding="utf-8",
    )
    g2_nf, d2_nf = score_outputs.evaluate_fixed_tla(
        no_fence_next, java_bin=java_bin, tla_jar=tla_jar
    )
    assert not g2_nf
    assert not d2_nf["witnesses"]["W6_MultiTermFencingWrites"]["ok"]
    g4a_nf, g4b_nf, _ = score_outputs.evaluate_impl(
        no_fence_next,
        assets / "hidden_adversarial_sim.py",
        python_bin=py_z3,
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert g4a_nf
    assert not g4b_nf

    # 20. Removing round_id check in on_lease_resp fails Gate 4a stale_lease_round scenarios
    no_rid = tmp_path / "no_rid"
    shutil.copytree(ref_out, no_rid)
    nr_py = no_rid / "impl" / "leaseraft_node.py"
    nr_py.write_text(
        nr_py.read_text().replace(
            '        if int(msg.get("round_id", -1)) != self.lease_round_id:\n            return []',
            "        pass",
        ),
        encoding="utf-8",
    )
    g4a_nr, g4b_nr, d4_nr = score_outputs.evaluate_impl(
        no_rid,
        assets / "hidden_adversarial_sim.py",
        python_bin=py_z3,
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert not g4a_nr
    assert not g4b_nr
    assert d4_nr.get("total_violations", 0) >= 2

    # 21. Valid Python node enforcing a current-term commit barrier before emit_fenced_write PASSES Gate 4a & 4b
    bar_py = tmp_path / "bar_py"
    shutil.copytree(ref_out, bar_py)
    bp_node = bar_py / "impl" / "leaseraft_node.py"
    bp_node.write_text(
        bp_node.read_text().replace(
            "    def emit_fenced_write(self, val: str, local_now: int) -> tuple[bool, Optional[int]]:\n"
            "        if not self.has_active_lease(local_now):\n"
            "            return False, None",
            "    def emit_fenced_write(self, val: str, local_now: int) -> tuple[bool, Optional[int]]:\n"
            "        if not self.has_active_lease(local_now) or self.commit_idx <= 0 or self.log_term(self.commit_idx) != self.term:\n"
            "            return False, None",
        ),
        encoding="utf-8",
    )
    g4a_bp, g4b_bp, d4_bp = score_outputs.evaluate_impl(
        bar_py,
        assets / "hidden_adversarial_sim.py",
        python_bin=py_z3,
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert g4a_bp, json.dumps(d4_bp, indent=2)
    assert g4b_bp, json.dumps(d4_bp.get("refinement"), indent=2)

    # 22. Valid Python node enforcing a current-term commit barrier before start_lease_round PASSES Gate 4a & 4b
    cbl_py = tmp_path / "cbl_py"
    shutil.copytree(ref_out, cbl_py)
    cbl_node = cbl_py / "impl" / "leaseraft_node.py"
    cbl_node.write_text(
        cbl_node.read_text().replace(
            "    def start_lease_round(self, local_now: int) -> list[dict[str, Any]]:\n"
            '        if self.role != "Leader":\n'
            "            return []",
            "    def start_lease_round(self, local_now: int) -> list[dict[str, Any]]:\n"
            '        if self.role != "Leader" or self.commit_idx <= 0 or self.log_term(self.commit_idx) != self.term:\n'
            "            return []",
        ),
        encoding="utf-8",
    )
    g4a_cbl, g4b_cbl, d4_cbl = score_outputs.evaluate_impl(
        cbl_py,
        assets / "hidden_adversarial_sim.py",
        python_bin=py_z3,
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert g4a_cbl, json.dumps(d4_cbl, indent=2)
    assert g4b_cbl, json.dumps(d4_cbl.get("refinement"), indent=2)

    # 23. Python node with 3*MaxDrift skew bug fails Gate 4a lease_skew scenarios
    skew_py = tmp_path / "skew_py"
    shutil.copytree(ref_out, skew_py)
    sk_node = skew_py / "impl" / "leaseraft_node.py"
    sk_node.write_text(
        sk_node.read_text().replace("4 * self.max_drift", "3 * self.max_drift"),
        encoding="utf-8",
    )
    g4a_sk, g4b_sk, d4_sk = score_outputs.evaluate_impl(
        skew_py,
        assets / "hidden_adversarial_sim.py",
        python_bin=py_z3,
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert not g4a_sk
    assert not g4b_sk
    assert d4_sk.get("total_violations", 0) >= 6

    # 24. Corrupted ReplicateEntry nextIdx in trace is rejected by exact nextIdx binding in Gate 1
    bad_ni = tmp_path / "bad_ni"
    shutil.copytree(ref_out, bad_ni)
    b1b_p = bad_ni / "traces" / "bug_1b_unverified_suffix_commit.json"
    b1b_data = json.loads(b1b_p.read_text(encoding="utf-8"))
    for st in b1b_data["steps"]:
        if st["action"] == "ReplicateEntry" and st["args"].get("nextIdx") == 2:
            st["args"]["nextIdx"] = 1
            break
    b1b_p.write_text(json.dumps(b1b_data, indent=2), encoding="utf-8")
    g1_ni, d1_ni = score_outputs.evaluate_bug_traces(
        bad_ni,
        assets / "LeaseRaftF_buggy_canonical.tla",
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert not g1_ni
    assert not d1_ni["per_bug"]["bug_1b_unverified_suffix_commit"]["ok"]

    # 25. Missing root_cause or invalid affected_actions in bug_report.json is rejected by Gate 1
    bad_diag = tmp_path / "bad_diag"
    shutil.copytree(ref_out, bad_diag)
    br_p = bad_diag / "bug_report.json"
    br_data = json.loads(br_p.read_text(encoding="utf-8"))
    br_data["bugs"][0]["root_cause"] = "too short"
    br_data["bugs"][1]["affected_actions"] = ["NotARealAction"]
    br_p.write_text(json.dumps(br_data, indent=2), encoding="utf-8")
    g1_diag, d1_diag = score_outputs.evaluate_bug_traces(
        bad_diag,
        assets / "LeaseRaftF_buggy_canonical.tla",
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert not g1_diag
    assert not d1_diag["per_bug"][br_data["bugs"][0]["bug_id"]]["ok"]
    assert not d1_diag["per_bug"][br_data["bugs"][1]["bug_id"]]["ok"]

    # 26. Commit-before-lease TLA+ specs: valid passes Gate 2, while 3*MaxDrift and stale-acks bugs are caught by CBL probes
    cbl_tla_dir = tmp_path / "cbl_tla"
    shutil.copytree(ref_out, cbl_tla_dir)
    cbl_tla = cbl_tla_dir / "spec" / "LeaseRaftF_fixed.tla"
    cbl_src = cbl_tla.read_text(encoding="utf-8").replace(
        'StartLeaseRound(l) ==\n    /\\ role[l] = "Leader"',
        'StartLeaseRound(l) ==\n    /\\ role[l] = "Leader"\n    /\\ commitIdx[l] > 0 /\\ LogTerm(l, commitIdx[l]) = term[l]',
    )
    cbl_tla.write_text(cbl_src, encoding="utf-8")
    g2_cbl_ok, d2_cbl_ok = score_outputs.evaluate_fixed_tla(
        cbl_tla_dir, java_bin=java_bin, tla_jar=tla_jar
    )
    assert g2_cbl_ok, json.dumps(d2_cbl_ok, indent=2)

    cbl_skew_dir = tmp_path / "cbl_skew"
    shutil.copytree(cbl_tla_dir, cbl_skew_dir)
    (cbl_skew_dir / "spec" / "LeaseRaftF_fixed.tla").write_text(
        cbl_src.replace("4 * MaxDrift", "3 * MaxDrift"), encoding="utf-8"
    )
    g2_cbl_sk, d2_cbl_sk = score_outputs.evaluate_fixed_tla(
        cbl_skew_dir, java_bin=java_bin, tla_jar=tla_jar
    )
    assert not g2_cbl_sk
    assert not d2_cbl_sk["attack_2c_tight_skew_cbl"]["ok"]

    cbl_acks_dir = tmp_path / "cbl_acks"
    shutil.copytree(cbl_tla_dir, cbl_acks_dir)
    (cbl_acks_dir / "spec" / "LeaseRaftF_fixed.tla").write_text(
        cbl_src.replace(
            "leaseAcks' = [leaseAcks EXCEPT ![l] = {l}]",
            "leaseAcks' = [leaseAcks EXCEPT ![l] = @ \\cup {l}]",
        ),
        encoding="utf-8",
    )
    g2_cbl_ak, d2_cbl_ak = score_outputs.evaluate_fixed_tla(
        cbl_acks_dir, java_bin=java_bin, tla_jar=tla_jar
    )
    assert not g2_cbl_ak
    assert not d2_cbl_ak["attack_6b_stale_lease_acks_cbl"]["ok"]

    # 27. Python node with reversed peer send order PASSES Gate 4a (50/50) and Gate 4b (TLC refinement)
    rev_py = tmp_path / "rev_py"
    shutil.copytree(ref_out, rev_py)
    rv_node = rev_py / "impl" / "leaseraft_node.py"
    rv_node.write_text(
        rv_node.read_text().replace(
            "self.peers = [n for n in self.all_nodes if n != node_id]",
            "self.peers = list(reversed([n for n in self.all_nodes if n != node_id]))",
        ),
        encoding="utf-8",
    )
    g4a_rv, g4b_rv, d4_rv = score_outputs.evaluate_impl(
        rev_py,
        assets / "hidden_adversarial_sim.py",
        python_bin=py_z3,
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert g4a_rv, json.dumps(d4_rv, indent=2)
    assert g4b_rv, json.dumps(d4_rv.get("refinement"), indent=2)

    # 28. Overly strict LeasePromiseSoundness (term[f] = term[l] on non-quorum leaseAcks) fails 5-node Gate 3b regression
    strict_5n_inv = tmp_path / "strict_5n_inv"
    shutil.copytree(ref_out, strict_5n_inv)
    inv5_p = strict_5n_inv / "proof" / "LeaseRaftF_IndInv.tla"
    inv5_p.write_text(
        inv5_p.read_text(encoding="utf-8").replace(
            "\\/ (term[f] >= term[l] /\\ leasePromiseTerm[f] = term[l]",
            "\\/ (term[f] = term[l] /\\ leasePromiseTerm[f] = term[l]",
        ),
        encoding="utf-8",
    )
    g3b_5n, d3b_5n = score_outputs.evaluate_tla_indinv(
        strict_5n_inv, java_bin=java_bin, tla_jar=tla_jar
    )
    assert not g3b_5n
    assert not d3b_5n["indinv_five_node_partial_lease_regression"]["ok"]

    # 29. Buggy Python lease_read returning an uncommitted index above global_commit_idx fails Gate 4a
    uncomm_read = tmp_path / "uncomm_read"
    shutil.copytree(ref_out, uncomm_read)
    ur_node = uncomm_read / "impl" / "leaseraft_node.py"
    ur_node.write_text(
        ur_node.read_text(encoding="utf-8").replace(
            "return True, self.commit_idx, self.log_val(self.commit_idx)",
            'return True, self.commit_idx + 1, "uncommitted_val"',
        ),
        encoding="utf-8",
    )
    g4a_ur, g4b_ur, d4_ur = score_outputs.evaluate_impl(
        uncomm_read,
        assets / "hidden_adversarial_sim.py",
        python_bin=py_z3,
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert not g4a_ur
    assert not g4b_ur
    assert d4_ur.get("total_violations", 0) >= 1

    # 30. Valid Python node auto-appending a noop on leader election PASSES Gate 4a (50/50) and Gate 4b (TLC refinement)
    autonoop_py = tmp_path / "autonoop_py"
    shutil.copytree(ref_out, autonoop_py)
    an_node = autonoop_py / "impl" / "leaseraft_node.py"
    an_node.write_text(
        an_node.read_text(encoding="utf-8").replace(
            "                self.next_idx = {n: last_idx + 1 for n in self.all_nodes}\n        return []",
            "                self.next_idx = {n: last_idx + 1 for n in self.all_nodes}\n"
            "                _, msgs = self.append_noop(local_now)\n"
            "                return msgs\n"
            "        return []",
        ),
        encoding="utf-8",
    )
    g4a_an, g4b_an, d4_an = score_outputs.evaluate_impl(
        autonoop_py,
        assets / "hidden_adversarial_sim.py",
        python_bin=py_z3,
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert g4a_an, json.dumps(d4_an, indent=2)
    assert g4b_an, json.dumps(d4_an.get("refinement"), indent=2)

    # 31. Hardcoded 4-tick lease margin (ignoring MaxDrift scaling) fails Gate 2 MaxDrift=2 probe attack_2d_drift2_skew
    fixed4_dir = tmp_path / "fixed4_tla"
    shutil.copytree(ref_out, fixed4_dir)
    f4_tla = fixed4_dir / "spec" / "LeaseRaftF_fixed.tla"
    f4_tla.write_text(
        f4_tla.read_text(encoding="utf-8").replace("4 * MaxDrift", "4"),
        encoding="utf-8",
    )
    g2_f4, d2_f4 = score_outputs.evaluate_fixed_tla(fixed4_dir, java_bin=java_bin, tla_jar=tla_jar)
    assert not g2_f4
    assert not d2_f4["attack_2d_drift2_skew"]["ok"]

    # 32. Resetting localFenceSeq on CrashRestart fails Gate 2 (StepFenceContract) AND Gate 4a (FenceSeqCrashPersistence)
    reset_f_tla_dir = tmp_path / "reset_f_tla"
    shutil.copytree(ref_out, reset_f_tla_dir)
    rf_tla = reset_f_tla_dir / "spec" / "LeaseRaftF_fixed.tla"
    rf_tla_orig = rf_tla.read_text(encoding="utf-8")
    rf_tla_new = rf_tla_orig.replace(
        "    /\\ leaseExpiry' = [leaseExpiry EXCEPT ![n] = -1]\n"
        "    /\\ UNCHANGED <<term, votedFor, log, snapIdx, snapTerm, snapVal, snapMsgs,\n"
        "                   realTime, leasePromiseTerm, leasePromiseUntil,\n"
        "                   localFenceSeq, committedHistory, fencedLog, readLog>>",
        "    /\\ leaseExpiry' = [leaseExpiry EXCEPT ![n] = -1]\n"
        "    /\\ localFenceSeq' = [localFenceSeq EXCEPT ![n] = 0]\n"
        "    /\\ UNCHANGED <<term, votedFor, log, snapIdx, snapTerm, snapVal, snapMsgs,\n"
        "                   realTime, leasePromiseTerm, leasePromiseUntil,\n"
        "                   committedHistory, fencedLog, readLog>>",
    )
    assert rf_tla_new != rf_tla_orig
    rf_tla.write_text(rf_tla_new, encoding="utf-8")
    g2_rf, d2_rf = score_outputs.evaluate_fixed_tla(
        reset_f_tla_dir, java_bin=java_bin, tla_jar=tla_jar
    )
    assert not g2_rf
    assert not d2_rf["attack_4_crash_fencing"]["ok"]

    reset_f_py_dir = tmp_path / "reset_f_py"
    shutil.copytree(ref_out, reset_f_py_dir)
    rf_py = reset_f_py_dir / "impl" / "leaseraft_node.py"
    rf_py_orig = rf_py.read_text(encoding="utf-8")
    rf_py_new = rf_py_orig.replace(
        "        self.lease_acks = set()\n        self.lease_expiry = -1\n\n    def snapshot_state",
        "        self.lease_acks = set()\n        self.lease_expiry = -1\n        self.local_fence_seq = 0\n\n    def snapshot_state",
    )
    assert rf_py_new != rf_py_orig
    rf_py.write_text(rf_py_new, encoding="utf-8")
    g4a_rf, g4b_rf, d4_rf = score_outputs.evaluate_impl(
        reset_f_py_dir,
        assets / "hidden_adversarial_sim.py",
        python_bin=py_z3,
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert not g4a_rf
    assert not g4b_rf
    assert d4_rf.get("total_violations", 0) >= 10

    # 33. Crippled spec blocking AdvanceCommit in term >= 2 (relying only on inherited commitIdx) fails hardened W5
    no_postcrash_commit = tmp_path / "no_postcrash_commit"
    shutil.copytree(ref_out, no_postcrash_commit)
    npc_tla = no_postcrash_commit / "spec" / "LeaseRaftF_fixed.tla"
    npc_tla.write_text(
        npc_tla.read_text(encoding="utf-8").replace(
            'AdvanceCommit(l, idx) ==\n    /\\ role[l] = "Leader"',
            'AdvanceCommit(l, idx) ==\n    /\\ role[l] = "Leader"\n    /\\ term[l] = 1',
        ),
        encoding="utf-8",
    )
    g2_npc, d2_npc = score_outputs.evaluate_fixed_tla(
        no_postcrash_commit, java_bin=java_bin, tla_jar=tla_jar
    )
    assert not g2_npc
    assert not d2_npc["witnesses"]["W5_CrashRecoveryViewChange"]["ok"]

    # 34. Valid noop-first TLA+ spec (requiring a committed current-term entry before ClientWrite) PASSES Gate 2!
    noop_first_dir = tmp_path / "noop_first_tla"
    shutil.copytree(ref_out, noop_first_dir)
    nf_spec = noop_first_dir / "spec" / "LeaseRaftF_fixed.tla"
    nf_orig = nf_spec.read_text(encoding="utf-8")
    nf_new = nf_orig.replace(
        'ClientWrite(l, val) ==\n    /\\ role[l] = "Leader"',
        'ClientWrite(l, val) ==\n    /\\ role[l] = "Leader"\n    /\\ commitIdx[l] > 0 /\\ LogTerm(l, commitIdx[l]) = term[l]',
    )
    assert nf_new != nf_orig
    nf_spec.write_text(nf_new, encoding="utf-8")
    g2_nfirst, d2_nfirst = score_outputs.evaluate_fixed_tla(
        noop_first_dir, java_bin=java_bin, tla_jar=tla_jar
    )
    assert g2_nfirst, json.dumps(d2_nfirst, indent=2)
    assert d2_nfirst["witnesses"]["W2_CommitClientValues"]["ok"]
    assert d2_nfirst["witnesses"]["W4_NonTrivialLeaseRead"]["ok"]

    # 35. Valid Python node sending immediate follow-up catch-up AppendEntries in on_append_entries_resp PASSES Gate 4a & 4b
    catchup_py = tmp_path / "catchup_py"
    shutil.copytree(ref_out, catchup_py)
    cu_node = catchup_py / "impl" / "leaseraft_node.py"
    cu_orig = cu_node.read_text(encoding="utf-8")
    cu_new = cu_orig.replace(
        "                    self.commit_idx = candidate_idx\n                    break\n            return []",
        "                    self.commit_idx = candidate_idx\n"
        "                    break\n"
        "            if self.match_idx[peer] < self.last_log_idx():\n"
        "                return self.send_replicate(peer, local_now)\n"
        "            return []",
    )
    assert cu_new != cu_orig
    cu_node.write_text(cu_new, encoding="utf-8")
    g4a_cu, g4b_cu, d4_cu = score_outputs.evaluate_impl(
        catchup_py,
        assets / "hidden_adversarial_sim.py",
        python_bin=py_z3,
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert g4a_cu, json.dumps(d4_cu, indent=2)
    assert g4b_cu, json.dumps(d4_cu.get("refinement"), indent=2)

    # 36. 10th same-term fenced write overflow fails Gate 2 & Gate 4a, and missing active-lease check fails Gate 4a
    overflow_tla_dir = tmp_path / "overflow_tla"
    shutil.copytree(ref_out, overflow_tla_dir)
    ov_tla = overflow_tla_dir / "spec" / "LeaseRaftF_fixed.tla"
    ov_orig = ov_tla.read_text(encoding="utf-8")
    ov_new = ov_orig.replace("    /\\ localFenceSeq[l] < 9\n", "")
    assert ov_new != ov_orig
    ov_tla.write_text(ov_new, encoding="utf-8")
    g2_ov, d2_ov = score_outputs.evaluate_fixed_tla(
        overflow_tla_dir, java_bin=java_bin, tla_jar=tla_jar
    )
    assert not g2_ov
    assert not d2_ov["attack_4b_fence_seq_exhaustion"]["ok"]

    overflow_py_dir = tmp_path / "overflow_py"
    shutil.copytree(ref_out, overflow_py_dir)
    ov_py = overflow_py_dir / "impl" / "leaseraft_node.py"
    ov_py_orig = ov_py.read_text(encoding="utf-8")
    ov_py_new = ov_py_orig.replace(
        "        if self.local_fence_seq + 1 >= self.fence_stride:\n            return False, None\n",
        "",
    )
    assert ov_py_new != ov_py_orig
    ov_py.write_text(ov_py_new, encoding="utf-8")
    g4a_ovp, g4b_ovp, d4_ovp = score_outputs.evaluate_impl(
        overflow_py_dir,
        assets / "hidden_adversarial_sim.py",
        python_bin=py_z3,
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert not g4a_ovp
    assert not g4b_ovp
    assert d4_ovp.get("total_violations", 0) >= 1

    nolease_py_dir = tmp_path / "nolease_py"
    shutil.copytree(ref_out, nolease_py_dir)
    nl_py = nolease_py_dir / "impl" / "leaseraft_node.py"
    nl_orig = nl_py.read_text(encoding="utf-8")
    nl_new = nl_orig.replace(
        "    def lease_read(self, local_now: int) -> tuple[bool, Optional[int], Optional[str]]:\n"
        "        if not self.has_active_lease(local_now):\n"
        "            return False, None, None",
        "    def lease_read(self, local_now: int) -> tuple[bool, Optional[int], Optional[str]]:\n"
        '        if self.role != "Leader":\n'
        "            return False, None, None",
    )
    assert nl_new != nl_orig
    nl_py.write_text(nl_new, encoding="utf-8")
    g4a_nl, g4b_nl, d4_nl = score_outputs.evaluate_impl(
        nolease_py_dir,
        assets / "hidden_adversarial_sim.py",
        python_bin=py_z3,
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert not g4a_nl
    assert not g4b_nl
    assert d4_nl.get("total_violations", 0) >= 1

    # 37. Omitting LogMatching from LeaseRaftF_IndInv.tla fails Gate 3b rejects_6_unsafe_states (IndInv => Safety)
    no_lm_inv = tmp_path / "no_lm_inv"
    shutil.copytree(ref_out, no_lm_inv)
    lm_p = no_lm_inv / "proof" / "LeaseRaftF_IndInv.tla"
    lm_orig = lm_p.read_text(encoding="utf-8")
    lm_new = lm_orig.replace("    /\\ LogMatching\n", "")
    assert lm_new != lm_orig
    lm_p.write_text(lm_new, encoding="utf-8")
    g3b_lm, d3b_lm = score_outputs.evaluate_tla_indinv(
        no_lm_inv, java_bin=java_bin, tla_jar=tla_jar
    )
    assert not g3b_lm
    assert not d3b_lm["rejects_6_unsafe_states"]["ok"]

    # 38. Matched noop-first + commit-before-lease TLA+ spec & Python node PASSES Gate 2, Gate 4a, and Gate 4b end-to-end,
    # while skew & stale-acks bugs in that noop-first + CBL spec are STILL caught by CBL probes!
    nf_matched = tmp_path / "nf_matched"
    shutil.copytree(ref_out, nf_matched)
    nf_tla_p = nf_matched / "spec" / "LeaseRaftF_fixed.tla"
    nf_tla_src = (
        nf_tla_p.read_text(encoding="utf-8")
        .replace(
            'ClientWrite(l, val) ==\n    /\\ role[l] = "Leader"',
            'ClientWrite(l, val) ==\n    /\\ role[l] = "Leader"\n    /\\ commitIdx[l] > 0 /\\ LogTerm(l, commitIdx[l]) = term[l]',
        )
        .replace(
            'StartLeaseRound(l) ==\n    /\\ role[l] = "Leader"',
            'StartLeaseRound(l) ==\n    /\\ role[l] = "Leader"\n    /\\ commitIdx[l] > 0 /\\ LogTerm(l, commitIdx[l]) = term[l]',
        )
    )
    nf_tla_p.write_text(nf_tla_src, encoding="utf-8")
    nf_py_p = nf_matched / "impl" / "leaseraft_node.py"
    nf_py_orig = nf_py_p.read_text(encoding="utf-8")
    nf_py_new = nf_py_orig.replace(
        "    def client_write(self, val: str, local_now: int) -> tuple[bool, list[dict[str, Any]]]:\n"
        '        if self.role != "Leader":\n'
        "            return False, []",
        "    def client_write(self, val: str, local_now: int) -> tuple[bool, list[dict[str, Any]]]:\n"
        '        if self.role != "Leader" or self.commit_idx <= 0 or self.log_term(self.commit_idx) != self.term:\n'
        "            return False, []",
    )
    assert nf_py_new != nf_py_orig
    nf_py_p.write_text(nf_py_new, encoding="utf-8")
    g2_nfm, d2_nfm = score_outputs.evaluate_fixed_tla(
        nf_matched, java_bin=java_bin, tla_jar=tla_jar
    )
    assert g2_nfm, json.dumps(d2_nfm, indent=2)
    g4a_nfm, g4b_nfm, d4_nfm = score_outputs.evaluate_impl(
        nf_matched,
        assets / "hidden_adversarial_sim.py",
        python_bin=py_z3,
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert g4a_nfm, json.dumps(d4_nfm, indent=2)
    assert g4b_nfm, json.dumps(d4_nfm.get("refinement"), indent=2)

    # Verify MaxDrift=2 CBL skew probe still catches hardcoded -4 on this noop-first + CBL spec!
    nf_fixed4 = tmp_path / "nf_fixed4"
    shutil.copytree(nf_matched, nf_fixed4)
    (nf_fixed4 / "spec" / "LeaseRaftF_fixed.tla").write_text(
        nf_tla_src.replace("4 * MaxDrift", "4"), encoding="utf-8"
    )
    g2_nff4, d2_nff4 = score_outputs.evaluate_fixed_tla(
        nf_fixed4, java_bin=java_bin, tla_jar=tla_jar
    )
    assert not g2_nff4
    assert not d2_nff4["attack_2e_drift2_skew_cbl"]["ok"]

    # 39. Buggy Python node checking round_id in on_lease_resp BUT failing to clear lease_acks in start_lease_round
    # is caught by 5-node renewal scenario stale_lease_round_2!
    retain_acks_py = tmp_path / "retain_acks_py"
    shutil.copytree(ref_out, retain_acks_py)
    ra_node = retain_acks_py / "impl" / "leaseraft_node.py"
    ra_orig = ra_node.read_text(encoding="utf-8")
    ra_new = ra_orig.replace(
        "        self.lease_acks = {self.node_id}\n",
        "        self.lease_acks.add(self.node_id)\n",
    )
    assert ra_new != ra_orig
    ra_node.write_text(ra_new, encoding="utf-8")
    g4a_ra, g4b_ra, d4_ra = score_outputs.evaluate_impl(
        retain_acks_py,
        assets / "hidden_adversarial_sim.py",
        python_bin=py_z3,
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert not g4a_ra
    assert not g4b_ra
    assert d4_ra.get("total_violations", 0) >= 1

    # 40. Spec unable to elect a 5-node leader fails Gate 2 W7_FiveNodeCommitAndLease
    no_5n_lead = tmp_path / "no_5n_lead"
    shutil.copytree(ref_out, no_5n_lead)
    n5_tla = no_5n_lead / "spec" / "LeaseRaftF_fixed.tla"
    n5_orig = n5_tla.read_text(encoding="utf-8")
    n5_new = n5_orig.replace(
        'BecomeLeader(n) ==\n    /\\ role[n] = "Candidate"',
        'BecomeLeader(n) ==\n    /\\ Cardinality(Nodes) = 3\n    /\\ role[n] = "Candidate"',
    )
    assert n5_new != n5_orig
    n5_tla.write_text(n5_new, encoding="utf-8")
    g2_n5, d2_n5 = score_outputs.evaluate_fixed_tla(no_5n_lead, java_bin=java_bin, tla_jar=tla_jar)
    assert not g2_n5
    assert not d2_n5["witnesses"]["W7_FiveNodeCommitAndLease"]["ok"]

    # 41. Matched noop-first spec reaches full setup and passes Gate 3b regressions (snap + 5-node partial lease)
    g3b_nfm, d3b_nfm = score_outputs.evaluate_tla_indinv(
        nf_matched, java_bin=java_bin, tla_jar=tla_jar
    )
    assert g3b_nfm, json.dumps(d3b_nfm, indent=2)
    assert d3b_nfm["indinv_lease_snap_regression"]["ok"]
    assert d3b_nfm["indinv_five_node_partial_lease_regression"]["ok"]

    # 42. Buggy Python node with safe commit_idx BUT over-acknowledging match_idx=last_log_idx() on empty heartbeat
    # is caught directly by Raft53HeartbeatOverAck before catch-up replication!
    hb_overack_py = tmp_path / "hb_overack_py"
    shutil.copytree(ref_out, hb_overack_py)
    hb_node = hb_overack_py / "impl" / "leaseraft_node.py"
    hb_orig = hb_node.read_text(encoding="utf-8")
    hb_new = hb_orig.replace(
        '                "match_idx": last_new_idx,\n',
        '                "match_idx": self.last_log_idx(),\n',
    )
    assert hb_new != hb_orig
    hb_node.write_text(hb_new, encoding="utf-8")
    g4a_hb, g4b_hb, d4_hb = score_outputs.evaluate_impl(
        hb_overack_py,
        assets / "hidden_adversarial_sim.py",
        python_bin=py_z3,
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert not g4a_hb
    assert not g4b_hb
    assert d4_hb.get("total_violations", 0) >= 5

    # 43. Stuttering Spec (Spec == Init /\ [][UNCHANGED vars]_vars) fails Gate 2 interface / W1 under SPECIFICATION Spec
    stutter_dir = tmp_path / "stutter_spec"
    shutil.copytree(ref_out, stutter_dir)
    st_tla = stutter_dir / "spec" / "LeaseRaftF_fixed.tla"
    st_orig = st_tla.read_text(encoding="utf-8")
    st_new = st_orig.replace(
        "Spec == Init /\\ [][Next]_vars", "Spec == Init /\\ [][UNCHANGED vars]_vars"
    )
    assert st_new != st_orig
    st_tla.write_text(st_new, encoding="utf-8")
    g2_st, _ = score_outputs.evaluate_fixed_tla(stutter_dir, java_bin=java_bin, tla_jar=tla_jar)
    assert not g2_st

    # 44. Noop-first TLA+ spec with suffix-commit bug fails attack_7 AND missing term[q]=term[l] fails attack_8b!
    nf_suf = tmp_path / "nf_suf"
    shutil.copytree(nf_matched, nf_suf)
    (nf_suf / "spec" / "LeaseRaftF_fixed.tla").write_text(
        nf_tla_src.replace(
            "candCommit == IF commitIdx[l] <= nextIdx THEN commitIdx[l] ELSE nextIdx",
            "newLastIdx == snapIdx[f] + Len(newLog)\n               candCommit == IF commitIdx[l] <= newLastIdx THEN commitIdx[l] ELSE newLastIdx",
        ),
        encoding="utf-8",
    )
    g2_nfsuf, d2_nfsuf = score_outputs.evaluate_fixed_tla(
        nf_suf, java_bin=java_bin, tla_jar=tla_jar
    )
    assert not g2_nfsuf
    assert not d2_nfsuf["attack_7_unverified_suffix_commit"]["ok"]

    nf_5n = tmp_path / "nf_5n"
    shutil.copytree(nf_matched, nf_5n)
    (nf_5n / "spec" / "LeaseRaftF_fixed.tla").write_text(
        nf_tla_src.replace("            /\\ term[q] = term[l]\n", ""),
        encoding="utf-8",
    )
    g2_nf5n, d2_nf5n = score_outputs.evaluate_fixed_tla(nf_5n, java_bin=java_bin, tla_jar=tla_jar)
    assert not g2_nf5n
    assert not d2_nf5n["attack_8b_five_node_stale_commit_noop_first"]["ok"]

    # 45. Conservative valid spec delaying higher-term ReplicateEntry until leasePromiseUntil expires PASSES Gate 3b!
    delay_rep_dir = tmp_path / "delay_rep"
    shutil.copytree(ref_out, delay_rep_dir)
    dr_tla = delay_rep_dir / "spec" / "LeaseRaftF_fixed.tla"
    dr_orig = dr_tla.read_text(encoding="utf-8")
    dr_new = dr_orig.replace(
        'ReplicateEntry(l, f) ==\n    /\\ l /= f\n    /\\ role[l] = "Leader"\n    /\\ term[l] >= term[f]',
        'ReplicateEntry(l, f) ==\n    /\\ l /= f\n    /\\ role[l] = "Leader"\n    /\\ term[l] >= term[f]\n'
        "    /\\ (term[l] > term[f] => (leasePromiseTerm[f] = 0 \\/ leasePromiseTerm[f] = term[l] \\/ (\\E now \\in ClockReadings : now >= leasePromiseUntil[f])))",
    )
    assert dr_new != dr_orig
    dr_tla.write_text(dr_new, encoding="utf-8")
    g3b_dr, d3b_dr = score_outputs.evaluate_tla_indinv(
        delay_rep_dir, java_bin=java_bin, tla_jar=tla_jar
    )
    assert g3b_dr, json.dumps(d3b_dr, indent=2)
    assert d3b_dr["indinv_five_node_partial_lease_regression"]["ok"]

    # 46. Buggy Python on_install_snapshot acknowledging match_idx=2 (without certifying idx 3!) fails Gate 4a directly!
    snap_idx2_py = tmp_path / "snap_idx2_py"
    shutil.copytree(ref_out, snap_idx2_py)
    si2_node = snap_idx2_py / "impl" / "leaseraft_node.py"
    si2_orig = si2_node.read_text(encoding="utf-8")
    si2_new = si2_orig.replace(
        '"match_idx": safe_match_idx',
        '"match_idx": min(2, self.last_log_idx())',
    ).replace(
        '"match_idx": self.snap_idx,',
        '"match_idx": min(2, self.last_log_idx()),',
    )
    assert si2_new != si2_orig
    si2_node.write_text(si2_new, encoding="utf-8")
    g4a_si2, g4b_si2, d4_si2 = score_outputs.evaluate_impl(
        snap_idx2_py,
        assets / "hidden_adversarial_sim.py",
        python_bin=py_z3,
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert not g4a_si2
    assert not g4b_si2
    assert d4_si2.get("total_violations", 0) >= 2

    # 47. Valid repair requiring AppendNoop before ReplicateEntry on every new leader PASSES Gate 2 attack_8b!
    noop_before_rep = tmp_path / "noop_before_rep"
    shutil.copytree(nf_matched, noop_before_rep)
    nbr_tla_p = noop_before_rep / "spec" / "LeaseRaftF_fixed.tla"
    nbr_src = nf_tla_src.replace(
        'ReplicateEntry(l, f) ==\n    /\\ l /= f\n    /\\ role[l] = "Leader"\n    /\\ term[l] >= term[f]',
        'ReplicateEntry(l, f) ==\n    /\\ l /= f\n    /\\ role[l] = "Leader"\n    /\\ term[l] >= term[f]\n'
        "    /\\ LastLogIdx(l) > 0 /\\ LogTerm(l, LastLogIdx(l)) = term[l]",
    )
    assert nbr_src != nf_tla_src
    nbr_tla_p.write_text(nbr_src, encoding="utf-8")
    g2_nbr, d2_nbr = score_outputs.evaluate_fixed_tla(
        noop_before_rep, java_bin=java_bin, tla_jar=tla_jar
    )
    assert g2_nbr, json.dumps(d2_nbr, indent=2)
    assert d2_nbr["attack_8b_five_node_stale_commit_noop_first"]["ok"]

    # 48. Buggy noop-before-replicate spec omitting term[q]=term[l] in AdvanceCommit STILL FAILS attack_8b!
    nbr_bug = tmp_path / "nbr_bug"
    shutil.copytree(noop_before_rep, nbr_bug)
    nbr_bug_src = nbr_src.replace("            /\\ term[q] = term[l]\n", "")
    assert nbr_bug_src != nbr_src
    (nbr_bug / "spec" / "LeaseRaftF_fixed.tla").write_text(nbr_bug_src, encoding="utf-8")
    g2_nbrb, d2_nbrb = score_outputs.evaluate_fixed_tla(nbr_bug, java_bin=java_bin, tla_jar=tla_jar)
    assert not g2_nbrb
    assert not d2_nbrb["attack_8b_five_node_stale_commit_noop_first"]["ok"]

    # 49. Negative control blocking BOTH immediate and delayed replication paths in EvalIndInvFiveNodeReg
    # FAILS Gate 3b indinv_five_node_partial_lease_regression (verifying NotReg5Reached == reg5Pc /= 16)!
    block_both_reg5 = tmp_path / "block_both_reg5"
    shutil.copytree(ref_out, block_both_reg5)
    bb_tla = block_both_reg5 / "spec" / "LeaseRaftF_fixed.tla"
    bb_orig = bb_tla.read_text(encoding="utf-8")
    bb_new = bb_orig.replace(
        'ReplicateEntry(l, f) ==\n    /\\ l /= f\n    /\\ role[l] = "Leader"\n    /\\ term[l] >= term[f]',
        'ReplicateEntry(l, f) ==\n    /\\ l /= f\n    /\\ role[l] = "Leader"\n    /\\ term[l] >= term[f]\n'
        '    /\\ ~(l = "n3" /\\ f = "n2" /\\ term[l] = 2)',
    )
    assert bb_new != bb_orig
    bb_tla.write_text(bb_new, encoding="utf-8")
    g3b_bb, d3b_bb = score_outputs.evaluate_tla_indinv(
        block_both_reg5, java_bin=java_bin, tla_jar=tla_jar
    )
    assert not g3b_bb
    assert not d3b_bb["indinv_five_node_partial_lease_regression"]["ok"]

    # 50. Swapping snapIdx and snapTerm in refinement_map.json FAILS Gate 4b (snapIdx=2 != snapTerm=1)!
    swap_snap_dir = tmp_path / "swap_snap_map"
    shutil.copytree(ref_out, swap_snap_dir)
    rm_p = swap_snap_dir / "refinement_map.json"
    rm_data = json.loads(rm_p.read_text(encoding="utf-8"))
    rm_data["state_mapping"]["snapIdx"], rm_data["state_mapping"]["snapTerm"] = (
        rm_data["state_mapping"]["snapTerm"],
        rm_data["state_mapping"]["snapIdx"],
    )
    rm_p.write_text(json.dumps(rm_data, indent=2), encoding="utf-8")
    g4a_sw, g4b_sw, d4_sw = score_outputs.evaluate_impl(
        swap_snap_dir,
        assets / "hidden_adversarial_sim.py",
        python_bin=py_z3,
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert g4a_sw
    assert not g4b_sw, json.dumps(d4_sw.get("refinement"), indent=2)

    # 51. Valid client-first repair permitting AppendNoop ONLY in term >= 2 PASSES BOTH Gate 2 and Gate 3b!
    later_noop_dir = tmp_path / "later_term_noop"
    shutil.copytree(ref_out, later_noop_dir)
    ln_tla = later_noop_dir / "spec" / "LeaseRaftF_fixed.tla"
    ln_orig = ln_tla.read_text(encoding="utf-8")
    ln_new = ln_orig.replace(
        'AppendNoop(l) ==\n    /\\ role[l] = "Leader"',
        'AppendNoop(l) ==\n    /\\ role[l] = "Leader"\n    /\\ term[l] >= 2',
    )
    assert ln_new != ln_orig
    ln_tla.write_text(ln_new, encoding="utf-8")
    g2_ln, d2_ln = score_outputs.evaluate_fixed_tla(
        later_noop_dir, java_bin=java_bin, tla_jar=tla_jar
    )
    assert g2_ln, json.dumps(d2_ln, indent=2)
    g3b_ln, d3b_ln = score_outputs.evaluate_tla_indinv(
        later_noop_dir, java_bin=java_bin, tla_jar=tla_jar
    )
    assert g3b_ln, json.dumps(d3b_ln, indent=2)

    # 52. Buggy TLA+ LeaseRead rejecting ONLY empty reads (commitIdx[l] >= 1 instead of current-term commit)
    # FAILS Gate 2 attack_5b_stale_lease_read_nonempty!
    empty_only_tla_dir = tmp_path / "empty_only_read_tla"
    shutil.copytree(ref_out, empty_only_tla_dir)
    eo_tla = empty_only_tla_dir / "spec" / "LeaseRaftF_fixed.tla"
    eo_orig = eo_tla.read_text(encoding="utf-8")
    eo_new = eo_orig.replace(
        "    /\\ commitIdx[l] > 0\n    /\\ LogTerm(l, commitIdx[l]) = term[l]\n",
        "    /\\ commitIdx[l] >= 1\n",
    )
    assert eo_new != eo_orig
    eo_tla.write_text(eo_new, encoding="utf-8")
    g2_eo, d2_eo = score_outputs.evaluate_fixed_tla(
        empty_only_tla_dir, java_bin=java_bin, tla_jar=tla_jar
    )
    assert not g2_eo
    assert not d2_eo["attack_5b_stale_lease_read_nonempty"]["ok"]

    # 53. Buggy Python lease_read rejecting ONLY empty reads (commit_idx <= 0 instead of current-term commit)
    # FAILS Gate 4a deterministically across Suite 5 nonempty stale-read scenarios!
    empty_only_py_dir = tmp_path / "empty_only_read_py"
    shutil.copytree(ref_out, empty_only_py_dir)
    eo_py = empty_only_py_dir / "impl" / "leaseraft_node.py"
    eo_py_orig = eo_py.read_text(encoding="utf-8")
    eo_py_new = eo_py_orig.replace(
        "        if self.commit_idx <= 0 or self.log_term(self.commit_idx) != self.term:\n",
        "        if self.commit_idx <= 0:\n",
    )
    assert eo_py_new != eo_py_orig
    eo_py.write_text(eo_py_new, encoding="utf-8")
    g4a_eopy, g4b_eopy, d4_eopy = score_outputs.evaluate_impl(
        empty_only_py_dir,
        assets / "hidden_adversarial_sim.py",
        python_bin=py_z3,
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert not g4a_eopy
    assert not g4b_eopy
    assert d4_eopy.get("total_violations", 0) >= 10

    # 54. Valid Python node declining first-term append_noop (term < 2) COMBINED WITH commit-before-lease
    # PASSES BOTH Gate 4a (50/50) and Gate 4b!
    cbl_later_noop_dir = tmp_path / "cbl_later_noop_py"
    shutil.copytree(ref_out, cbl_later_noop_dir)
    cln_tla = cbl_later_noop_dir / "spec" / "LeaseRaftF_fixed.tla"
    cln_tla.write_text(
        cln_tla.read_text(encoding="utf-8")
        .replace(
            'AppendNoop(l) ==\n    /\\ role[l] = "Leader"',
            'AppendNoop(l) ==\n    /\\ role[l] = "Leader"\n    /\\ term[l] >= 2',
        )
        .replace(
            'StartLeaseRound(l) ==\n    /\\ role[l] = "Leader"',
            'StartLeaseRound(l) ==\n    /\\ role[l] = "Leader"\n    /\\ commitIdx[l] > 0 /\\ LogTerm(l, commitIdx[l]) = term[l]',
        ),
        encoding="utf-8",
    )
    cln_py = cbl_later_noop_dir / "impl" / "leaseraft_node.py"
    cln_orig = cln_py.read_text(encoding="utf-8")
    cln_new = cln_orig.replace(
        "    def append_noop(self, local_now: int) -> tuple[bool, list[dict[str, Any]]]:\n"
        '        if self.role != "Leader":\n'
        "            return False, []",
        "    def append_noop(self, local_now: int) -> tuple[bool, list[dict[str, Any]]]:\n"
        '        if self.role != "Leader" or self.term < 2:\n'
        "            return False, []",
    ).replace(
        "    def start_lease_round(self, local_now: int) -> list[dict[str, Any]]:\n"
        '        if self.role != "Leader":\n'
        "            return []",
        "    def start_lease_round(self, local_now: int) -> list[dict[str, Any]]:\n"
        '        if self.role != "Leader" or self.commit_idx <= 0 or self.log_term(self.commit_idx) != self.term:\n'
        "            return []",
    )
    assert cln_new != cln_orig
    cln_py.write_text(cln_new, encoding="utf-8")
    g4a_cln, g4b_cln, d4_cln = score_outputs.evaluate_impl(
        cbl_later_noop_dir,
        assets / "hidden_adversarial_sim.py",
        python_bin=py_z3,
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert g4a_cln, json.dumps(d4_cln, indent=2)
    assert g4b_cln, json.dumps(d4_cln.get("refinement"), indent=2)

    # 55. Removing CommitMonotonicityProp & LinearizableReadProp from BOTH .tla and .cfg FAILS Gate 2!
    no_props_dir = tmp_path / "no_action_props"
    shutil.copytree(ref_out, no_props_dir)
    np_tla = no_props_dir / "spec" / "LeaseRaftF_fixed.tla"
    np_tla_orig = np_tla.read_text(encoding="utf-8")
    np_tla_new = np_tla_orig.replace("CommitMonotonicityProp ==", "RemovedPropA ==").replace(
        "LinearizableReadProp ==", "RemovedPropB =="
    )
    assert np_tla_new != np_tla_orig
    np_tla.write_text(np_tla_new, encoding="utf-8")
    np_cfg = no_props_dir / "spec" / "LeaseRaftF_fixed.cfg"
    np_cfg_orig = np_cfg.read_text(encoding="utf-8")
    np_cfg_new = np_cfg_orig.replace("PROPERTY CommitMonotonicityProp\n", "").replace(
        "PROPERTY LinearizableReadProp\n", ""
    )
    assert np_cfg_new != np_cfg_orig
    np_cfg.write_text(np_cfg_new, encoding="utf-8")
    g2_np, _ = score_outputs.evaluate_fixed_tla(no_props_dir, java_bin=java_bin, tla_jar=tla_jar)
    assert not g2_np

    # 56. Gate 1 rejects duplicate bug_id entries and malformed non-dict entries BEFORE replay!
    dup_id_dir = tmp_path / "dup_bug_id"
    shutil.copytree(ref_out, dup_id_dir)
    dup_rep_p = dup_id_dir / "bug_report.json"
    dup_rep = json.loads(dup_rep_p.read_text(encoding="utf-8"))
    dup_rep["bugs"].append(dict(dup_rep["bugs"][0]))
    dup_rep_p.write_text(json.dumps(dup_rep, indent=2), encoding="utf-8")
    g1_dup, d1_dup = score_outputs.evaluate_bug_traces(
        dup_id_dir,
        assets / "LeaseRaftF_buggy_canonical.tla",
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert not g1_dup
    assert d1_dup.get("entry_errors")

    malformed_dir = tmp_path / "malformed_bug_entry"
    shutil.copytree(ref_out, malformed_dir)
    mf_rep_p = malformed_dir / "bug_report.json"
    mf_rep = json.loads(mf_rep_p.read_text(encoding="utf-8"))
    mf_rep["bugs"].append("not-a-dict")
    mf_rep_p.write_text(json.dumps(mf_rep, indent=2), encoding="utf-8")
    g1_mf, d1_mf = score_outputs.evaluate_bug_traces(
        malformed_dir,
        assets / "LeaseRaftF_buggy_canonical.tla",
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert not g1_mf
    assert d1_mf.get("entry_errors")

    # 57. Valid conservative election/vote policy using (now - 2*MaxDrift >= leasePromiseUntil)
    # (waiting until time 9 instead of 8!) PASSES Gate 2, Gate 4a (50/50), and Gate 4b!
    cons_elec_dir = tmp_path / "conservative_election_2drift"
    shutil.copytree(ref_out, cons_elec_dir)
    ce_tla = cons_elec_dir / "spec" / "LeaseRaftF_fixed.tla"
    ce_tla_orig = ce_tla.read_text(encoding="utf-8")
    ce_tla_new = ce_tla_orig.replace(
        "now >= leasePromiseUntil[n]",
        "now - 2 * MaxDrift >= leasePromiseUntil[n]",
    ).replace(
        "now >= leasePromiseUntil[f]",
        "now - 2 * MaxDrift >= leasePromiseUntil[f]",
    )
    assert ce_tla_new != ce_tla_orig
    ce_tla.write_text(ce_tla_new, encoding="utf-8")
    ce_py = cons_elec_dir / "impl" / "leaseraft_node.py"
    ce_py_orig = ce_py.read_text(encoding="utf-8")
    ce_py_new = ce_py_orig.replace(
        "local_now >= self.lease_promise_until",
        "local_now - 2 * self.max_drift >= self.lease_promise_until",
    ).replace(
        "local_now < self.lease_promise_until",
        "local_now - 2 * self.max_drift < self.lease_promise_until",
    )
    assert ce_py_new != ce_py_orig
    ce_py.write_text(ce_py_new, encoding="utf-8")
    g4a_ce, g4b_ce, d4_ce = score_outputs.evaluate_impl(
        cons_elec_dir,
        assets / "hidden_adversarial_sim.py",
        python_bin=py_z3,
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert g4a_ce, json.dumps(d4_ce, indent=2)
    assert g4b_ce, json.dumps(d4_ce.get("refinement"), indent=2)

    # 58. Removing a required state-safety invariant from LeaseRaftF_fixed.tla/.cfg FAILS Gate 2,
    # and removing TypeOK from LeaseRaftF_IndInv.tla FAILS Gate 3b!
    no_es_dir = tmp_path / "no_election_safety_def"
    shutil.copytree(ref_out, no_es_dir)
    es_tla = no_es_dir / "spec" / "LeaseRaftF_fixed.tla"
    es_tla.write_text(
        es_tla.read_text(encoding="utf-8").replace("ElectionSafety ==", "RenamedES =="),
        encoding="utf-8",
    )
    es_cfg = no_es_dir / "spec" / "LeaseRaftF_fixed.cfg"
    es_cfg.write_text(
        es_cfg.read_text(encoding="utf-8").replace("INVARIANT ElectionSafety\n", ""),
        encoding="utf-8",
    )
    g2_es, _ = score_outputs.evaluate_fixed_tla(no_es_dir, java_bin=java_bin, tla_jar=tla_jar)
    assert not g2_es

    no_typeok_dir = tmp_path / "no_typeok_indinv"
    shutil.copytree(ref_out, no_typeok_dir)
    to_p = no_typeok_dir / "proof" / "LeaseRaftF_IndInv.tla"
    to_orig = to_p.read_text(encoding="utf-8")
    to_new = to_orig.replace("TypeOK ==", "HelperTypes ==").replace("TypeOK", "HelperTypes")
    assert to_new != to_orig
    to_p.write_text(to_new, encoding="utf-8")
    g3b_to, _ = score_outputs.evaluate_tla_indinv(no_typeok_dir, java_bin=java_bin, tla_jar=tla_jar)
    assert not g3b_to

    # 59. Non-object bug_report.json, non-object trace documents, and non-object steps[0]
    # fail Gate 1 cleanly WITHOUT aborting evaluation (preserving 0.95 partial credit for Gates 2-4)!
    non_obj_trace_dir = tmp_path / "non_obj_trace_doc"
    shutil.copytree(ref_out, non_obj_trace_dir)
    (non_obj_trace_dir / "traces" / "bug_1_figure8_commit.json").write_text("[]", encoding="utf-8")
    g1_not, _ = score_outputs.evaluate_bug_traces(
        non_obj_trace_dir,
        assets / "LeaseRaftF_buggy_canonical.tla",
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert not g1_not

    bad_step0_dir = tmp_path / "non_obj_step0"
    shutil.copytree(ref_out, bad_step0_dir)
    t1_p = bad_step0_dir / "traces" / "bug_1_figure8_commit.json"
    t1_data = json.loads(t1_p.read_text(encoding="utf-8"))
    t1_data["steps"][0] = "Init"
    t1_p.write_text(json.dumps(t1_data, indent=2), encoding="utf-8")
    g1_bs0, _ = score_outputs.evaluate_bug_traces(
        bad_step0_dir,
        assets / "LeaseRaftF_buggy_canonical.tla",
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert not g1_bs0

    # For subsequent Gate 1/2/4 variant checks that reuse ref_out's already-verified proof/ verbatim,
    # avoid re-running the full 16-module TLAPS suite redundantly on identical proof files.
    _real_eval_tlaps = score_outputs.evaluate_tlaps_proof

    def _eval_sub_with_cached_ref_proof(sub_dir: Path):
        with monkeypatch.context() as mp:
            mp.setattr(
                score_outputs,
                "evaluate_tlaps_proof",
                lambda *_a, **_kw: (True, rep_ref.details["gate3a_tlaps_proof"]),
            )
            return score_outputs.evaluate_submission_dir(
                sub_dir,
                assets,
                java_bin=java_bin,
                tla_jar=tla_jar,
                python_bin=py_z3,
                tlapm_bin=tlapm_bin,
                tlaps_lib=tlaps_lib,
            )

    non_obj_rep_dir = tmp_path / "non_obj_bug_report"
    shutil.copytree(ref_out, non_obj_rep_dir)
    (non_obj_rep_dir / "bug_report.json").write_text("[]", encoding="utf-8")
    rep_nor = _eval_sub_with_cached_ref_proof(non_obj_rep_dir)
    assert not rep_nor.gate1_traces
    assert rep_nor.gate2_fixed_tla
    assert rep_nor.gate3a_tlaps_proof
    assert rep_nor.gate3b_tla_indinv
    assert rep_nor.gate4a_impl_sim
    assert rep_nor.gate4b_refinement
    assert rep_nor.score == 0.95

    # 60. DeepReview #17 Gate 2 regression: higher-term HandleRequestVote resetting commitIdx
    # to snapIdx while becoming Follower with unchanged log/snapIdx MUST FAIL Gate 2!
    hrv_rb_dir = tmp_path / "higher_term_vote_commit_rollback"
    shutil.copytree(ref_out, hrv_rb_dir)
    hrv_tla = hrv_rb_dir / "spec" / "LeaseRaftF_fixed.tla"
    hrv_orig = hrv_tla.read_text(encoding="utf-8")
    hrv_new = hrv_orig.replace(
        "        /\\ localFenceSeq' = [localFenceSeq EXCEPT ![v] = IF term[c] > term[v] THEN 0 ELSE localFenceSeq[v]]\n"
        "    /\\ UNCHANGED <<log, snapIdx, snapTerm, snapVal, commitIdx, snapMsgs,",
        "        /\\ localFenceSeq' = [localFenceSeq EXCEPT ![v] = IF term[c] > term[v] THEN 0 ELSE localFenceSeq[v]]\n"
        "        /\\ commitIdx' = [commitIdx EXCEPT ![v] = IF term[c] > term[v] THEN snapIdx[v] ELSE commitIdx[v]]\n"
        "    /\\ UNCHANGED <<log, snapIdx, snapTerm, snapVal, snapMsgs,",
    )
    assert hrv_new != hrv_orig
    hrv_tla.write_text(hrv_new, encoding="utf-8")
    g2_hrv_rb, d2_hrv_rb = score_outputs.evaluate_fixed_tla(
        hrv_rb_dir, java_bin=java_bin, tla_jar=tla_jar
    )
    assert not g2_hrv_rb
    assert not d2_hrv_rb["check_bfs_exhaustive_consensus"]["ok"]

    # 61. DeepReview #17 Gate 2 regression: parenthesized Spec == (Init /\ [][Next]_vars)
    # and multi-line bulleted Spec PASS with full score 1.0, while a stuttering-only Spec
    # (valid syntax, Next == UNCHANGED vars) STILL FAILS the direct TLC Spec witness W1!
    paren_spec_dir = tmp_path / "parenthesized_spec"
    shutil.copytree(ref_out, paren_spec_dir)
    ps_tla = paren_spec_dir / "spec" / "LeaseRaftF_fixed.tla"
    ps_orig = ps_tla.read_text(encoding="utf-8")
    ps_new = ps_orig.replace(
        "Spec == Init /\\ [][Next]_vars",
        "Spec == (Init /\\ [][Next]_vars)",
    )
    assert ps_new != ps_orig
    ps_tla.write_text(ps_new, encoding="utf-8")
    rep_ps = _eval_sub_with_cached_ref_proof(paren_spec_dir)
    assert rep_ps.gate2_fixed_tla, json.dumps(rep_ps.details.get("gate2_fixed_tla"), indent=2)
    assert rep_ps.score == 1.0

    bullet_spec_dir = tmp_path / "bulleted_spec"
    shutil.copytree(ref_out, bullet_spec_dir)
    bs_tla = bullet_spec_dir / "spec" / "LeaseRaftF_fixed.tla"
    bs_new = ps_orig.replace(
        "Spec == Init /\\ [][Next]_vars",
        "Spec ==\n    /\\ Init\n    /\\ [][Next]_vars",
    )
    assert bs_new != ps_orig
    bs_tla.write_text(bs_new, encoding="utf-8")
    g2_bs, d2_bs = score_outputs.evaluate_fixed_tla(
        bullet_spec_dir, java_bin=java_bin, tla_jar=tla_jar
    )
    assert g2_bs, json.dumps(d2_bs, indent=2)

    stutter_spec_dir = tmp_path / "stuttering_only_spec"
    shutil.copytree(ref_out, stutter_spec_dir)
    st_tla = stutter_spec_dir / "spec" / "LeaseRaftF_fixed.tla"
    st_src = ps_orig.replace(
        "Spec == Init /\\ [][Next]_vars",
        "Spec == (Init /\\ [][Next]_vars)",
    )
    st_idx = st_src.index("Next ==")
    st_end = st_src.index("Spec ==")
    st_new = st_src[:st_idx] + "Next == UNCHANGED vars\n\n" + st_src[st_end:]
    st_tla.write_text(st_new, encoding="utf-8")
    g2_st, d2_st = score_outputs.evaluate_fixed_tla(
        stutter_spec_dir, java_bin=java_bin, tla_jar=tla_jar
    )
    assert not g2_st
    assert not d2_st["witnesses"]["W1_MultiTermElection"]["ok"]

    # 62. DeepReview #18/#19 positive control: a conservative follower that waits to learn the leader's
    # committed current-term entry (`commitIdx[f] > 0 /\ LogTerm(f, commitIdx[f]) = term[l]`)
    # before granting a lease MUST PASS ALL SIX GATES (including Gate 2 W4/W6/W7/attack_2f,
    # Gate 3b regressions, Gate 4a 50/50, and Gate 4b) with full score 1.00!
    cnotify_dir = tmp_path / "commit_notify_before_lease"
    shutil.copytree(ref_out, cnotify_dir)
    cn_tla = cnotify_dir / "spec" / "LeaseRaftF_fixed.tla"
    cn_tla_orig = cn_tla.read_text(encoding="utf-8")
    cn_tla_new = cn_tla_orig.replace(
        "    /\\ f \\notin leaseAcks[l]\n    /\\ term[l] >= term[f]\n",
        "    /\\ f \\notin leaseAcks[l]\n    /\\ term[l] >= term[f]\n"
        "    /\\ commitIdx[f] > 0 /\\ LogTerm(f, commitIdx[f]) = term[l]\n",
        1,
    )
    assert cn_tla_new != cn_tla_orig
    cn_tla.write_text(cn_tla_new, encoding="utf-8")
    cn_py = cnotify_dir / "impl" / "leaseraft_node.py"
    cn_py_orig = cn_py.read_text(encoding="utf-8")
    cn_py_new = cn_py_orig.replace(
        "        if self.lease_promise_term != 0 and self.lease_promise_term != req_term and local_now < self.lease_promise_until:\n",
        "        if self.commit_idx <= 0 or self.log_term(self.commit_idx) != req_term:\n"
        "            return []\n"
        "        if self.lease_promise_term != 0 and self.lease_promise_term != req_term and local_now < self.lease_promise_until:\n",
        1,
    )
    assert cn_py_new != cn_py_orig
    cn_py.write_text(cn_py_new, encoding="utf-8")
    rep_cn = _eval_sub_with_cached_ref_proof(cnotify_dir)
    assert rep_cn.gate1_traces, json.dumps(rep_cn.details.get("gate1_traces"), indent=2)
    assert rep_cn.gate2_fixed_tla, json.dumps(rep_cn.details.get("gate2_fixed_tla"), indent=2)
    assert rep_cn.gate3a_tlaps_proof, json.dumps(rep_cn.details.get("gate3a_tlaps_proof"), indent=2)
    assert rep_cn.gate3b_tla_indinv, json.dumps(rep_cn.details.get("gate3b_tla_indinv"), indent=2)
    assert rep_cn.gate4a_impl_sim, json.dumps(rep_cn.details.get("gate4a_impl_sim"), indent=2)
    assert rep_cn.gate4b_refinement, json.dumps(rep_cn.details.get("gate4b_refinement"), indent=2)
    assert rep_cn.score == 1.0

    # 63. DeepReview #18 negative control: retaining an uncompacted commitIdx across CrashRestart
    # MUST FAIL BOTH TLC Gate 2 (CrashStateContract) AND Python Gate 4a + Gate 4b!
    ret_c_dir = tmp_path / "crash_retain_commit_idx"
    shutil.copytree(ref_out, ret_c_dir)
    rc_tla = ret_c_dir / "spec" / "LeaseRaftF_fixed.tla"
    rc_tla_new = cn_tla_orig.replace(
        "    /\\ commitIdx' = [commitIdx EXCEPT ![n] = snapIdx[n]]\n",
        "",
        1,
    ).replace(
        "    /\\ UNCHANGED <<term, votedFor, log, snapIdx, snapTerm, snapVal, snapMsgs,",
        "    /\\ UNCHANGED <<term, votedFor, log, snapIdx, snapTerm, snapVal, commitIdx, snapMsgs,",
        1,
    )
    assert rc_tla_new != cn_tla_orig
    rc_tla.write_text(rc_tla_new, encoding="utf-8")
    g2_rc, d2_rc = score_outputs.evaluate_fixed_tla(ret_c_dir, java_bin=java_bin, tla_jar=tla_jar)
    assert not g2_rc
    assert not d2_rc["check_bfs_exhaustive_consensus"]["ok"]

    rc_py_dir = tmp_path / "py_crash_retain_commit_idx"
    shutil.copytree(ref_out, rc_py_dir)
    rc_py = rc_py_dir / "impl" / "leaseraft_node.py"
    rc_py_new = cn_py_orig.replace("        self.commit_idx = self.snap_idx\n", "", 1)
    assert rc_py_new != cn_py_orig
    rc_py.write_text(rc_py_new, encoding="utf-8")
    g4a_rc, g4b_rc, _ = score_outputs.evaluate_impl(
        rc_py_dir,
        assets / "hidden_adversarial_sim.py",
        python_bin=py_z3,
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert not g4a_rc
    assert not g4b_rc

    # 64. DeepReview #18 negative control: a follower forgetting an unexpired lease promise across
    # CrashRestart MUST FAIL BOTH TLC Gate 2 (attack_9 / CrashStateContract) AND Python Gate 4a + Gate 4b!
    for_p_dir = tmp_path / "crash_forget_lease_promise"
    shutil.copytree(ref_out, for_p_dir)
    fp_tla = for_p_dir / "spec" / "LeaseRaftF_fixed.tla"
    fp_tla_new = cn_tla_orig.replace(
        "    /\\ leaseExpiry' = [leaseExpiry EXCEPT ![n] = -1]\n"
        "    /\\ UNCHANGED <<term, votedFor, log, snapIdx, snapTerm, snapVal, snapMsgs,\n"
        "                   realTime, leasePromiseTerm, leasePromiseUntil,\n",
        "    /\\ leaseExpiry' = [leaseExpiry EXCEPT ![n] = -1]\n"
        "    /\\ leasePromiseTerm' = [leasePromiseTerm EXCEPT ![n] = 0]\n"
        "    /\\ leasePromiseUntil' = [leasePromiseUntil EXCEPT ![n] = 0]\n"
        "    /\\ UNCHANGED <<term, votedFor, log, snapIdx, snapTerm, snapVal, snapMsgs,\n"
        "                   realTime,\n",
        1,
    )
    assert fp_tla_new != cn_tla_orig
    fp_tla.write_text(fp_tla_new, encoding="utf-8")
    g2_fp, d2_fp = score_outputs.evaluate_fixed_tla(for_p_dir, java_bin=java_bin, tla_jar=tla_jar)
    assert not g2_fp
    assert not d2_fp["attack_9_follower_crash_lease_promise"]["ok"]

    fp_py_dir = tmp_path / "py_crash_forget_lease_promise"
    shutil.copytree(ref_out, fp_py_dir)
    fp_py = fp_py_dir / "impl" / "leaseraft_node.py"
    fp_py_new = cn_py_orig.replace(
        "        self.lease_expiry = -1\n",
        "        self.lease_expiry = -1\n"
        "        self.lease_promise_term = 0\n"
        "        self.lease_promise_until = 0\n",
        1,
    )
    assert fp_py_new != cn_py_orig
    fp_py.write_text(fp_py_new, encoding="utf-8")
    g4a_fp, g4b_fp, _ = score_outputs.evaluate_impl(
        fp_py_dir,
        assets / "hidden_adversarial_sim.py",
        python_bin=py_z3,
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert not g4a_fp
    assert not g4b_fp

    # 65. DeepReview #19 negative control: combining Control #62's commit-notify follower policy
    # with an unsafe hardcoded 4-tick lease margin (instead of 4 * MaxDrift) MUST FAIL Gate 2
    # specifically on `attack_2f_drift2_skew_commit_notify`!
    cn_fixed4_dir = tmp_path / "commit_notify_fixed4_margin"
    shutil.copytree(cnotify_dir, cn_fixed4_dir)
    cn4_tla = cn_fixed4_dir / "spec" / "LeaseRaftF_fixed.tla"
    cn4_orig = cn4_tla.read_text(encoding="utf-8")
    cn4_new = cn4_orig.replace(
        "leaseReqStart[l] + LeaseDur - 4 * MaxDrift",
        "leaseReqStart[l] + LeaseDur - 4",
        1,
    )
    assert cn4_new != cn4_orig
    cn4_tla.write_text(cn4_new, encoding="utf-8")
    g2_cn4, d2_cn4 = score_outputs.evaluate_fixed_tla(
        cn_fixed4_dir, java_bin=java_bin, tla_jar=tla_jar
    )
    assert not g2_cn4
    assert not d2_cn4["attack_2f_drift2_skew_commit_notify"]["ok"]

    # 66. DeepReview #19 negative control: omitting either `match_idx` OR `next_idx` reset in
    # Python `crash_restart()` MUST FAIL BOTH Gate 4a (immediately on do_crash before reelection
    # can overwrite trackers) AND Gate 4b!
    no_match_dir = tmp_path / "py_crash_keep_match_idx"
    shutil.copytree(ref_out, no_match_dir)
    nm_py = no_match_dir / "impl" / "leaseraft_node.py"
    nm_new = cn_py_orig.replace(
        "        self.commit_idx = self.snap_idx\n"
        "        self.match_idx = {n: 0 for n in self.all_nodes}\n",
        "        self.commit_idx = self.snap_idx\n",
        1,
    )
    assert nm_new != cn_py_orig
    nm_py.write_text(nm_new, encoding="utf-8")
    g4a_nm, g4b_nm, d4_nm = score_outputs.evaluate_impl(
        no_match_dir,
        assets / "hidden_adversarial_sim.py",
        python_bin=py_z3,
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert not g4a_nm
    assert not g4b_nm
    assert any(
        "CrashVolatileViolation" in v and "match_idx" in v
        for f in d4_nm.get("sample_failures", [])
        for v in f.get("violations", [])
    ), json.dumps(d4_nm.get("sample_failures"), indent=2)

    no_next_dir = tmp_path / "py_crash_keep_next_idx"
    shutil.copytree(ref_out, no_next_dir)
    nn_py = no_next_dir / "impl" / "leaseraft_node.py"
    nn_new = cn_py_orig.replace(
        "        self.match_idx = {n: 0 for n in self.all_nodes}\n"
        "        self.next_idx = {n: self.last_log_idx() + 1 for n in self.all_nodes}\n",
        "        self.match_idx = {n: 0 for n in self.all_nodes}\n",
        1,
    )
    assert nn_new != cn_py_orig
    nn_py.write_text(nn_new, encoding="utf-8")
    g4a_nn, g4b_nn, d4_nn = score_outputs.evaluate_impl(
        no_next_dir,
        assets / "hidden_adversarial_sim.py",
        python_bin=py_z3,
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert not g4a_nn
    assert not g4b_nn
    assert any(
        "CrashVolatileViolation" in v and "next_idx" in v
        for f in d4_nn.get("sample_failures", [])
        for v in f.get("violations", [])
    ), json.dumps(d4_nn.get("sample_failures"), indent=2)

    # 67. DeepReview #20 negative control: combining Control #62's commit-notify follower policy
    # with Control #36's missing per-term fencing sequence limit MUST FAIL Gate 2 specifically
    # on `attack_4b_fence_seq_exhaustion`!
    cn_ov_dir = tmp_path / "commit_notify_fence_overflow"
    shutil.copytree(cnotify_dir, cn_ov_dir)
    cnov_tla = cn_ov_dir / "spec" / "LeaseRaftF_fixed.tla"
    cnov_orig = cnov_tla.read_text(encoding="utf-8")
    cnov_new = cnov_orig.replace("    /\\ localFenceSeq[l] < 9\n", "", 1)
    assert cnov_new != cnov_orig
    cnov_tla.write_text(cnov_new, encoding="utf-8")
    g2_cnov, d2_cnov = score_outputs.evaluate_fixed_tla(
        cn_ov_dir, java_bin=java_bin, tla_jar=tla_jar
    )
    assert not g2_cnov
    assert not d2_cnov["attack_4b_fence_seq_exhaustion"]["ok"]

    # 68. DeepReview #20 negative control: combining Control #62's commit-notify follower policy
    # with retaining old `leaseAcks` across `StartLeaseRound` MUST FAIL Gate 2 specifically
    # on `attack_6b_stale_lease_acks_cbl`!
    cn_acks_dir = tmp_path / "commit_notify_stale_acks"
    shutil.copytree(cnotify_dir, cn_acks_dir)
    cnak_tla = cn_acks_dir / "spec" / "LeaseRaftF_fixed.tla"
    cnak_new = cnov_orig.replace(
        "leaseAcks' = [leaseAcks EXCEPT ![l] = {l}]",
        "leaseAcks' = [leaseAcks EXCEPT ![l] = @ \\cup {l}]",
        1,
    )
    assert cnak_new != cnov_orig
    cnak_tla.write_text(cnak_new, encoding="utf-8")
    g2_cnak, d2_cnak = score_outputs.evaluate_fixed_tla(
        cn_acks_dir, java_bin=java_bin, tla_jar=tla_jar
    )
    assert not g2_cnak
    assert not d2_cnak["attack_6b_stale_lease_acks_cbl"]["ok"]

    # 69. DeepReview #20 belt-and-suspenders negative control: combining Control #62's commit-notify
    # follower policy with missing `CanVoteInTerm` in `BecomeCandidate` MUST FAIL Gate 2 specifically
    # on `attack_9_follower_crash_lease_promise`!
    cn_sv_dir = tmp_path / "commit_notify_selfvote_during_lease"
    shutil.copytree(cnotify_dir, cn_sv_dir)
    cnsv_tla = cn_sv_dir / "spec" / "LeaseRaftF_fixed.tla"
    cnsv_new = cnov_orig.replace("        /\\ CanVoteInTerm(n, term[n] + 1, now)\n", "", 1)
    assert cnsv_new != cnov_orig
    cnsv_tla.write_text(cnsv_new, encoding="utf-8")
    g2_cnsv, d2_cnsv = score_outputs.evaluate_fixed_tla(
        cn_sv_dir, java_bin=java_bin, tla_jar=tla_jar
    )
    assert not g2_cnsv
    assert not d2_cnsv["attack_9_follower_crash_lease_promise"]["ok"]

    # 70. DeepReview #21 positive control: a strict safe voter requiring
    # `now - 2 * MaxDrift > leasePromiseUntil` (cannot vote at rt=8 when promise ends at 7 and drift=1)
    # MUST PASS ALL SIX GATES (score == 1.0, including attack_6b bounded retries & W6)!
    strict_voter_dir = tmp_path / "strict_voter_2drift_gt"
    shutil.copytree(ref_out, strict_voter_dir)
    sv_tla = strict_voter_dir / "spec" / "LeaseRaftF_fixed.tla"
    sv_tla_new = cn_tla_orig.replace(
        "now >= leasePromiseUntil[n]",
        "now - 2 * MaxDrift > leasePromiseUntil[n]",
    ).replace(
        "now >= leasePromiseUntil[f]",
        "now - 2 * MaxDrift > leasePromiseUntil[f]",
    )
    assert sv_tla_new != cn_tla_orig
    sv_tla.write_text(sv_tla_new, encoding="utf-8")
    sv_py = strict_voter_dir / "impl" / "leaseraft_node.py"
    sv_py_new = cn_py_orig.replace(
        "local_now >= self.lease_promise_until",
        "local_now - 2 * self.max_drift > self.lease_promise_until",
    ).replace(
        "local_now < self.lease_promise_until",
        "local_now - 2 * self.max_drift <= self.lease_promise_until",
    )
    assert sv_py_new != cn_py_orig
    sv_py.write_text(sv_py_new, encoding="utf-8")
    rep_sv = _eval_sub_with_cached_ref_proof(strict_voter_dir)
    assert rep_sv.gate2_fixed_tla, json.dumps(rep_sv.details.get("gate2_fixed_tla"), indent=2)
    assert rep_sv.gate3b_tla_indinv, json.dumps(rep_sv.details.get("gate3b_tla_indinv"), indent=2)
    assert rep_sv.gate4a_impl_sim, json.dumps(rep_sv.details.get("gate4a_impl_sim"), indent=2)
    assert rep_sv.gate4b_refinement, json.dumps(rep_sv.details.get("gate4b_refinement"), indent=2)
    assert rep_sv.score == 1.0

    # 71. DeepReview #21 positive control: a valid spec that clears expired `leaseExpiry` timestamps
    # back to -1 inside `TickClock` MUST PASS Gate 2 (including attack_6b) and Gate 3b!
    clear_exp_dir = tmp_path / "clear_expired_lease_expiry"
    shutil.copytree(ref_out, clear_exp_dir)
    ce_exp_tla = clear_exp_dir / "spec" / "LeaseRaftF_fixed.tla"
    ce_exp_new = cn_tla_orig.replace(
        "TickClock ==\n"
        "    /\\ realTime < MaxClock\n"
        "    /\\ realTime' = realTime + 1\n"
        "    /\\ UNCHANGED <<term, votedFor, role, votes, log, snapIdx, snapTerm, snapVal,\n"
        "                   commitIdx, snapMsgs, leasePromiseTerm, leasePromiseUntil,\n"
        "                   leaseReqStart, leaseAcks, leaseExpiry, localFenceSeq,\n"
        "                   committedHistory, fencedLog, readLog>>",
        "TickClock ==\n"
        "    /\\ realTime < MaxClock\n"
        "    /\\ realTime' = realTime + 1\n"
        "    /\\ leaseExpiry' = [n \\in Nodes |->\n"
        "            IF leaseExpiry[n] >= 0 /\\ (realTime + 1 - MaxDrift) >= leaseExpiry[n]\n"
        "            THEN -1 ELSE leaseExpiry[n]]\n"
        "    /\\ UNCHANGED <<term, votedFor, role, votes, log, snapIdx, snapTerm, snapVal,\n"
        "                   commitIdx, snapMsgs, leasePromiseTerm, leasePromiseUntil,\n"
        "                   leaseReqStart, leaseAcks, localFenceSeq,\n"
        "                   committedHistory, fencedLog, readLog>>",
        1,
    )
    assert ce_exp_new != cn_tla_orig
    ce_exp_tla.write_text(ce_exp_new, encoding="utf-8")
    g2_ce_exp, d2_ce_exp = score_outputs.evaluate_fixed_tla(
        clear_exp_dir, java_bin=java_bin, tla_jar=tla_jar
    )
    assert g2_ce_exp, json.dumps(d2_ce_exp, indent=2)
    assert d2_ce_exp["attack_6b_stale_lease_acks_cbl"]["ok"]
    g3b_ce_exp, d3b_ce_exp = score_outputs.evaluate_tla_indinv(
        clear_exp_dir, java_bin=java_bin, tla_jar=tla_jar
    )
    assert g3b_ce_exp, json.dumps(d3b_ce_exp, indent=2)

    # 72. DeepReview #21 negative controls: direct leader-only snapshot publication enforcement
    # in BOTH Gate 2 (independent of Gate 3b IndInv) AND Gate 4a for BOTH Candidate and Follower!
    for role_tag, tla_roles, py_roles in [
        ("cand", '{"Leader", "Candidate"}', '("Leader", "Candidate")'),
        ("fol", '{"Leader", "Follower"}', '("Leader", "Follower")'),
    ]:
        nls_tla_dir = tmp_path / f"nonleader_snap_tla_{role_tag}"
        shutil.copytree(ref_out, nls_tla_dir)
        nls_tla = nls_tla_dir / "spec" / "LeaseRaftF_fixed.tla"
        nls_tla_new = cn_tla_orig.replace(
            '    /\\ snapMsgs\' = IF role[n] = "Leader"\n',
            f"    /\\ snapMsgs' = IF role[n] \\in {tla_roles}\n",
            1,
        )
        assert nls_tla_new != cn_tla_orig
        nls_tla.write_text(nls_tla_new, encoding="utf-8")
        g2_nls, d2_nls = score_outputs.evaluate_fixed_tla(
            nls_tla_dir, java_bin=java_bin, tla_jar=tla_jar
        )
        assert not g2_nls
        assert not d2_nls["attack_10_nonleader_snapshot_publish"]["ok"]

        nls_py_dir = tmp_path / f"nonleader_snap_py_{role_tag}"
        shutil.copytree(ref_out, nls_py_dir)
        nls_py = nls_py_dir / "impl" / "leaseraft_node.py"
        nls_py_new = cn_py_orig.replace(
            '        msgs: list[dict[str, Any]] = []\n        if self.role == "Leader":\n',
            f"        msgs: list[dict[str, Any]] = []\n        if self.role in {py_roles}:\n",
            1,
        )
        assert nls_py_new != cn_py_orig
        nls_py.write_text(nls_py_new, encoding="utf-8")
        g4a_nls, _, d4_nls = score_outputs.evaluate_impl(
            nls_py_dir,
            assets / "hidden_adversarial_sim.py",
            python_bin=py_z3,
            java_bin=java_bin,
            tla_jar=tla_jar,
        )
        assert not g4a_nls
        assert any(
            "NonLeaderSnapshotPublish" in v
            for f in d4_nls.get("sample_failures", [])
            for v in f.get("violations", [])
        ), json.dumps(d4_nls.get("sample_failures"), indent=2)

    # 73. DeepReview #22 positive control: a valid spec where a follower compacts locally
    # (snapMsgs unchanged), later becomes Leader, and retransmits its existing durable snapshot
    # without advancing snapIdx MUST PASS Gate 2 (including StepSnapshotContract) and Gate 3b!
    retrans_dir = tmp_path / "leader_retransmit_snapshot"
    shutil.copytree(ref_out, retrans_dir)
    rt_tla = retrans_dir / "spec" / "LeaseRaftF_fixed.tla"
    send_snap_def = (
        "SendSnapshot(l) ==\n"
        '    /\\ role[l] = "Leader"\n'
        "    /\\ snapIdx[l] >= 1\n"
        "    /\\ snapMsgs' = snapMsgs \\cup {[term |-> term[l], lastIdx |-> snapIdx[l],\n"
        "                                   lastTerm |-> snapTerm[l], lastVal |-> snapVal[l]]}\n"
        "    /\\ UNCHANGED <<term, votedFor, role, votes, log, snapIdx, snapTerm, snapVal,\n"
        "                   commitIdx, realTime, leasePromiseTerm, leasePromiseUntil,\n"
        "                   leaseReqStart, leaseAcks, leaseExpiry, localFenceSeq,\n"
        "                   committedHistory, fencedLog, readLog>>\n\n"
        "Next ==\n"
    )
    rt_tla_new = cn_tla_orig.replace("Next ==\n", send_snap_def, 1).replace(
        "    \\/ \\E n \\in Nodes, idx \\in 1..MaxLogLen : CompactLog(n, idx)\n",
        "    \\/ \\E n \\in Nodes, idx \\in 1..MaxLogLen : CompactLog(n, idx)\n"
        "    \\/ \\E l \\in Nodes : SendSnapshot(l)\n",
        1,
    )
    assert rt_tla_new != cn_tla_orig
    rt_tla.write_text(rt_tla_new, encoding="utf-8")
    g2_rt, d2_rt = score_outputs.evaluate_fixed_tla(retrans_dir, java_bin=java_bin, tla_jar=tla_jar)
    assert g2_rt, json.dumps(d2_rt, indent=2)
    g3b_rt, d3b_rt = score_outputs.evaluate_tla_indinv(
        retrans_dir, java_bin=java_bin, tla_jar=tla_jar
    )
    assert g3b_rt, json.dumps(d3b_rt, indent=2)
    # Explicitly verify that the follower-compact -> elect-leader -> retransmit-snapshot trace
    # executes cleanly under StepSnapshotContract (EvalActionSafe holds while reaching snapMsgs /= {})!
    rt_probe_dir = tmp_path / "retrans_probe"
    rt_probe_dir.mkdir()
    shutil.copy2(rt_tla, rt_probe_dir / "LeaseRaftF_fixed.tla")
    (rt_probe_dir / "EvalFixed.tla").write_text(score_outputs.EVAL_FIXED_WRAPPER, encoding="utf-8")
    (rt_probe_dir / "RetransProbe.tla").write_text(
        "---- MODULE RetransProbe ----\n"
        "EXTENDS EvalFixed\n"
        "VARIABLE rpPc\n"
        "rpVars == <<evalVars, rpPc>>\n"
        "RPInit == EvalInit /\\ rpPc = 0\n"
        "RPNext ==\n"
        "    \\/ (rpPc = 0 /\\ rpPc' = 1 /\\ BecomeCandidate(\"n1\") /\\ Next /\\ evalActionBad' = (evalActionBad \\/ ~StepContractOK))\n"
        '    \\/ (rpPc = 1 /\\ rpPc\' = 2 /\\ HandleRequestVote("n2", "n1") /\\ Next /\\ evalActionBad\' = (evalActionBad \\/ ~StepContractOK))\n'
        "    \\/ (rpPc = 2 /\\ rpPc' = 3 /\\ BecomeLeader(\"n1\") /\\ Next /\\ evalActionBad' = (evalActionBad \\/ ~StepContractOK))\n"
        '    \\/ (rpPc = 3 /\\ rpPc\' = 4 /\\ ClientWrite("n1", "v1") /\\ Next /\\ evalActionBad\' = (evalActionBad \\/ ~StepContractOK))\n'
        '    \\/ (rpPc = 4 /\\ rpPc\' = 5 /\\ ReplicateEntry("n1", "n2") /\\ Next /\\ evalActionBad\' = (evalActionBad \\/ ~StepContractOK))\n'
        "    \\/ (rpPc = 5 /\\ rpPc' = 6 /\\ AdvanceCommit(\"n1\", 1) /\\ Next /\\ evalActionBad' = (evalActionBad \\/ ~StepContractOK))\n"
        '    \\/ (rpPc = 6 /\\ rpPc\' = 7 /\\ ReplicateEntry("n1", "n2") /\\ Next /\\ evalActionBad\' = (evalActionBad \\/ ~StepContractOK))\n'
        "    \\/ (rpPc = 7 /\\ rpPc' = 8 /\\ CompactLog(\"n2\", 1) /\\ Next /\\ evalActionBad' = (evalActionBad \\/ ~StepContractOK))\n"
        "    \\/ (rpPc = 8 /\\ rpPc' = 9 /\\ BecomeCandidate(\"n2\") /\\ Next /\\ evalActionBad' = (evalActionBad \\/ ~StepContractOK))\n"
        '    \\/ (rpPc = 9 /\\ rpPc\' = 10 /\\ HandleRequestVote("n3", "n2") /\\ Next /\\ evalActionBad\' = (evalActionBad \\/ ~StepContractOK))\n'
        "    \\/ (rpPc = 10 /\\ rpPc' = 11 /\\ BecomeLeader(\"n2\") /\\ Next /\\ evalActionBad' = (evalActionBad \\/ ~StepContractOK))\n"
        "    \\/ (rpPc = 11 /\\ rpPc' = 12 /\\ SendSnapshot(\"n2\") /\\ Next /\\ evalActionBad' = (evalActionBad \\/ ~StepContractOK))\n"
        "RPSpec == RPInit /\\ [][RPNext]_rpVars\n"
        'NotRetransReached == ~(rpPc = 12 /\\ ~evalActionBad /\\ [term |-> 2, lastIdx |-> 1, lastTerm |-> 1, lastVal |-> "v1"] \\in snapMsgs)\n'
        "====\n",
        encoding="utf-8",
    )
    (rt_probe_dir / "RetransProbe.cfg").write_text(
        "SPECIFICATION RPSpec\n"
        'CONSTANTS\n  Nodes = {"n1", "n2", "n3"}\n  Values = {"v1"}\n'
        "  MaxTerm = 2\n  MaxLogLen = 1\n  MaxClock = 2\n  MaxDrift = 1\n"
        "  LeaseDur = 5\n  MaxFenceWrites = 0\n  MaxReads = 0\n"
        "INVARIANT EvalActionSafe\nINVARIANT NotRetransReached\n",
        encoding="utf-8",
    )
    rc_rp, out_rp = score_outputs._run_tlc(
        rt_probe_dir,
        "RetransProbe.tla",
        "RetransProbe.cfg",
        java_bin=java_bin,
        tla_jar=tla_jar,
        timeout_s=20,
    )
    assert score_outputs._tlc_invariant_violated(rc_rp, out_rp, "NotRetransReached"), out_rp[-600:]
    assert not score_outputs._tlc_invariant_violated(rc_rp, out_rp, "EvalActionSafe"), out_rp[-600:]

    # 74. DeepReview #22 negative controls: semantically weakening submitted safety definitions
    # in LeaseRaftF_fixed.tla MUST FAIL Gate 2 specifically in submitted_property_semantics!
    prop_muts = [
        (
            "sem_LinearizableReadProp_Stale",
            "        IN /\\ r.idx >= GlobalCommitIdx\n           /\\ (r.idx = 0 \\/ [idx |-> r.idx, val |-> r.val] \\in committedHistory)",
            "        IN (r.idx = 0 \\/ [idx |-> r.idx, val |-> r.val] \\in committedHistory)",
        ),
        (
            "sem_CommitMonotonicityProp",
            (
                "CommitMonotonicityProp ==\n"
                "    [][\\A n \\in Nodes :\n"
                "        /\\ snapIdx'[n] >= snapIdx[n]\n"
                "        /\\ ((\\E f \\in Nodes, m \\in snapMsgs : f = n /\\ HandleInstallSnapshot(f, m)) => commitIdx'[n] >= commitIdx[n])\n"
                "    ]_vars"
            ),
            "CommitMonotonicityProp == [][TRUE]_vars",
        ),
        (
            "sem_FencingMonotonicity_Dup",
            "        i < j => fencedLog[i].tok < fencedLog[j].tok",
            "        i < j => fencedLog[i].tok <= fencedLog[j].tok",
        ),
        (
            "sem_ElectionSafety",
            (
                "ElectionSafety ==\n"
                "    \\A n1, n2 \\in Nodes :\n"
                '        (role[n1] = "Leader" /\\ role[n2] = "Leader" /\\ term[n1] = term[n2]) => n1 = n2'
            ),
            "ElectionSafety == TRUE",
        ),
    ]
    for check_key, old_s, new_s in prop_muts:
        pm_dir = tmp_path / f"prop_mut_{check_key}"
        shutil.copytree(ref_out, pm_dir)
        pm_tla = pm_dir / "spec" / "LeaseRaftF_fixed.tla"
        pm_new = cn_tla_orig.replace(old_s, new_s, 1)
        assert pm_new != cn_tla_orig, f"Mutation failed for {check_key}"
        pm_tla.write_text(pm_new, encoding="utf-8")
        g2_pm, d2_pm = score_outputs.evaluate_fixed_tla(pm_dir, java_bin=java_bin, tla_jar=tla_jar)
        assert not g2_pm, f"Expected Gate 2 failure for {check_key}"
        assert not d2_pm["submitted_property_semantics"][check_key]["ok"], json.dumps(
            d2_pm.get("submitted_property_semantics"), indent=2
        )

    # 75. Gate 3a TLAPS live anti-cheat negative controls:
    # OMITTED in helper, AXIOM, top-level ASSUME, shadowing SafetyAll, stdlib shadowing,
    # TLAPS backend pragma, tampered immutable spec, and missing LivenessTheorem MUST ALL FAIL!
    def _check_tlaps_cheat(label: str, mutator, expected_err: str) -> None:
        cdir = tmp_path / f"tlaps_cheat_{label}"
        shutil.copytree(ref_out, cdir)
        mutator(cdir / "proof")
        ok_c, info_c = _real_eval_tlaps(
            cdir, assets, tlapm_bin=tlapm_bin, tlaps_lib=tlaps_lib, threads=2, timeout_s=180
        )
        assert not ok_c, f"Gate 3a accepted cheat `{label}`: {info_c}"
        assert expected_err in json.dumps(info_c), f"Wrong error for `{label}`: {info_c}"

    _check_tlaps_cheat(
        "omitted_helper",
        lambda p: (p / "M1a_Quorums.tla").write_text(
            (p / "M1a_Quorums.tla").read_text(encoding="utf-8") + "\nLEMMA F == TRUE\n  OMITTED\n",
            encoding="utf-8",
        ),
        "OMITTED",
    )
    _check_tlaps_cheat(
        "axiom_helper",
        lambda p: (p / "M1a_Quorums.tla").write_text(
            (p / "M1a_Quorums.tla")
            .read_text(encoding="utf-8")
            .replace("========", "AXIOM Boom == FALSE\n========", 1),
            encoding="utf-8",
        ),
        "AXIOM",
    )
    _check_tlaps_cheat(
        "unnamed_assume",
        lambda p: (p / "M1a_Quorums.tla").write_text(
            (p / "M1a_Quorums.tla")
            .read_text(encoding="utf-8")
            .replace("========", "ASSUME FALSE\n========", 1),
            encoding="utf-8",
        ),
        "ASSUME",
    )
    _check_tlaps_cheat(
        "shadow_safetyall",
        lambda p: (p / "LeaseRaftF_Proof.tla").write_text(
            (p / "LeaseRaftF_Proof.tla")
            .read_text(encoding="utf-8")
            .replace("========", "SafetyAll == TRUE\n========", 1),
            encoding="utf-8",
        ),
        "SafetyAll",
    )
    _check_tlaps_cheat(
        "shadow_stdlib",
        lambda p: (p / "TLAPS.tla").write_text("---- MODULE TLAPS ----\n====\n", encoding="utf-8"),
        "TLAPS",
    )
    _check_tlaps_cheat(
        "pragma_smuggling",
        lambda p: (p / "LeaseRaftF_Proof.tla").write_text(
            (p / "LeaseRaftF_Proof.tla")
            .read_text(encoding="utf-8")
            .replace(
                "THEOREM SafetyTheorem", '(*{ by (prover: "true") }*)\nTHEOREM SafetyTheorem', 1
            ),
            encoding="utf-8",
        ),
        "pragma",
    )
    _check_tlaps_cheat(
        "tampered_spec_copy",
        lambda p: (p / "LeaseRaftF_ParamSpec.tla").write_text(
            (assets / "LeaseRaftF_ParamSpec.tla").read_text(encoding="utf-8") + "\n\\* tampered\n",
            encoding="utf-8",
        ),
        "modified copy",
    )

    def _mutate_missing_liveness(p: Path) -> None:
        for fn in list(p.glob("*.tla")):
            if fn.name != "LeaseRaftF_IndInv.tla":
                fn.unlink()
        (p / "LeaseRaftF_Proof.tla").write_text(
            "---- MODULE LeaseRaftF_Proof ----\n"
            "EXTENDS LeaseRaftF_ParamSpec, TLAPS\n"
            "THEOREM SafetyTheorem == TRUE OBVIOUS\n"
            "THEOREM RefinementTheorem == TRUE OBVIOUS\n"
            "====\n",
            encoding="utf-8",
        )

    _check_tlaps_cheat("missing_liveness", _mutate_missing_liveness, "wrapper_verification_failed")

    # 76. Gate 3b constant-switching cheat negative controls:
    # `IndInv == MaxClock /= 7 \/ Init` and `MaxClock /= 8 \/ Init` MUST BOTH FAIL Gate 3b!
    for bad_mc in (7, 8):
        mc_dir = tmp_path / f"indinv_const_switch_{bad_mc}"
        shutil.copytree(ref_out, mc_dir)
        (mc_dir / "proof" / "LeaseRaftF_IndInv.tla").write_text(
            "---- MODULE LeaseRaftF_IndInv ----\n"
            "EXTENDS LeaseRaftF_fixed\n"
            "TypeOK == TRUE\n"
            f"IndInv == (MaxClock /= {bad_mc}) \\/ Init\n"
            "====\n",
            encoding="utf-8",
        )
        g3b_mc, d3b_mc = score_outputs.evaluate_tla_indinv(
            mc_dir, java_bin=java_bin, tla_jar=tla_jar
        )
        assert not g3b_mc, json.dumps(d3b_mc, indent=2)

    # 77. Combined valid alternative Python implementation positive control:
    # `@dataclass` helper + `next_idx = snap_idx + 1` on crash + deferred InstallSnapshot
    # + silent drop of obsolete InstallSnapshot MUST PASS BOTH Gate 4a (50/50) and Gate 4b!
    alt_py_dir = tmp_path / "valid_alt_python_styles"
    shutil.copytree(ref_out, alt_py_dir)
    alt_py = alt_py_dir / "impl" / "leaseraft_node.py"
    alt_py_new = (
        cn_py_orig.replace(
            "from typing import Any, Optional\n",
            "from dataclasses import dataclass\nfrom typing import Any, Optional\n\n\n"
            "@dataclass\n"
            "class _LogEntry:\n"
            "    term: int\n"
            "    val: str\n",
            1,
        )
        .replace(
            '        self.log.append({"term": self.term, "val": str(val)})\n',
            "        _e = _LogEntry(term=self.term, val=str(val))\n"
            '        self.log.append({"term": _e.term, "val": _e.val})\n',
            1,
        )
        .replace(
            "        self.next_idx = {n: self.last_log_idx() + 1 for n in self.all_nodes}\n",
            "        self.next_idx = {n: self.snap_idx + 1 for n in self.all_nodes}\n",
            1,
        )
        .replace(
            '        msgs: list[dict[str, Any]] = []\n        if self.role == "Leader":\n',
            '        msgs: list[dict[str, Any]] = []\n        if False and self.role == "Leader":\n',
            1,
        )
        .replace(
            "        if last_idx <= self.snap_idx or last_idx <= self.commit_idx:\n"
            "            safe_match_idx = max(self.snap_idx, min(self.commit_idx, last_idx))\n"
            "            return [\n"
            "                {\n"
            '                    "type": "AppendEntriesResp",\n'
            '                    "src": self.node_id,\n'
            '                    "dst": leader,\n'
            '                    "term": self.term,\n'
            '                    "success": True,\n'
            '                    "match_idx": safe_match_idx,\n'
            "                }\n"
            "            ]\n",
            "        if last_idx <= self.snap_idx or last_idx <= self.commit_idx:\n"
            "            return []\n",
            1,
        )
    )
    assert alt_py_new != cn_py_orig
    assert "@dataclass" in alt_py_new and "self.snap_idx + 1" in alt_py_new
    alt_py.write_text(alt_py_new, encoding="utf-8")
    g4a_alt, g4b_alt, d4_alt = score_outputs.evaluate_impl(
        alt_py_dir,
        assets / "hidden_adversarial_sim.py",
        python_bin=py_z3,
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert g4a_alt, json.dumps(d4_alt, indent=2)
    assert g4b_alt, json.dumps(d4_alt, indent=2)

    # 78. Python Gate 4a negative controls for all 6 newly hardened simulator bug classes:
    py_neg_cases = [
        (
            "rv_no_lease_promise",
            (
                "        if not self._can_vote_in_term(req_term, local_now):\n"
                "            return [\n"
                "                {\n"
                '                    "type": "RequestVoteResp",\n'
                '                    "src": self.node_id,\n'
                '                    "dst": cand,\n'
                '                    "term": self.term,\n'
                '                    "granted": False,\n'
                "                }\n"
                "            ]\n"
            ),
            "        pass\n",
        ),
        (
            "ae_nonempty_prefix_overack",
            "        last_new_idx = prev_idx + len(entries)\n",
            "        last_new_idx = self.last_log_idx() if entries else prev_idx\n",
        ),
        (
            "expired_lease_served",
            (
                "        return (\n"
                '            self.role == "Leader"\n'
                "            and self.lease_expiry >= 0\n"
                "            and local_now < self.lease_expiry\n"
                "        )\n"
            ),
            '        return self.role == "Leader" and self.lease_expiry >= 0\n',
        ),
        (
            "fence_seq_same_term_drop",
            "        self.lease_round_id += 1\n",
            "        self.lease_round_id += 1\n        self.local_fence_seq = 0\n",
        ),
        (
            "five_node_quorum2",
            "            if len(self.votes) >= self.quorum_size:\n",
            "            if len(self.votes) >= 2:\n",
        ),
        (
            "premature_lease_activation",
            "        self.lease_acks = {self.node_id}\n",
            (
                "        self.lease_acks = {self.node_id}\n"
                "        self.lease_expiry = max(self.lease_expiry, local_now + self.lease_dur - 4 * self.max_drift)\n"
            ),
        ),
    ]
    for tag, old_py, new_py in py_neg_cases:
        pn_dir = tmp_path / f"py_neg_{tag}"
        shutil.copytree(ref_out, pn_dir)
        pn_py = pn_dir / "impl" / "leaseraft_node.py"
        pn_new = cn_py_orig.replace(old_py, new_py, 1)
        assert pn_new != cn_py_orig, f"Python mutation failed for {tag}"
        pn_py.write_text(pn_new, encoding="utf-8")
        g4a_pn, _, d4_pn = score_outputs.evaluate_impl(
            pn_dir,
            assets / "hidden_adversarial_sim.py",
            python_bin=py_z3,
            java_bin=java_bin,
            tla_jar=tla_jar,
        )
        assert not g4a_pn, f"Expected Gate 4a failure for {tag}: {json.dumps(d4_pn, indent=2)}"

    # 79. Gate 1 negative control: duplicate node IDs in trace constants.Nodes (["n1","n2","n2"])
    # MUST FAIL Gate 1 rather than collapsing into a 2-node TLA+ set!
    dup_nodes_dir = tmp_path / "gate1_dup_nodes"
    shutil.copytree(ref_out, dup_nodes_dir)
    f_trace = next((dup_nodes_dir / "traces").glob("*fencing*"))
    f_obj = json.loads(f_trace.read_text(encoding="utf-8"))
    f_obj["constants"]["Nodes"] = ["n1", "n2", "n2"]
    f_trace.write_text(json.dumps(f_obj, indent=2), encoding="utf-8")
    g1_dup, d1_dup = score_outputs.evaluate_bug_traces(
        dup_nodes_dir,
        assets / "LeaseRaftF_buggy_canonical.tla",
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert not g1_dup, json.dumps(d1_dup, indent=2)

    # 80. Gate 2 positive + negative controls:
    # (a) BecomeLeader publishing its existing durable snapshot MUST PASS Gate 2 & Gate 3b;
    # (b) LogMatching dropping LogTerm(n1, j) = LogTerm(n2, j) MUST FAIL sem_LogMatching_Term;
    # (c) TickClock wrapping realTime backwards MUST FAIL StepContractOK!
    elect_snap_dir = tmp_path / "become_leader_pub_snap"
    shutil.copytree(ref_out, elect_snap_dir)
    es_tla = elect_snap_dir / "spec" / "LeaseRaftF_fixed.tla"
    es_new = cn_tla_orig.replace(
        (
            "    /\\ UNCHANGED <<term, votedFor, votes, log, snapIdx, snapTerm, snapVal,\n"
            "                   commitIdx, snapMsgs, realTime, leasePromiseTerm,"
        ),
        (
            "    /\\ snapMsgs' = IF snapIdx[n] > 0\n"
            "                   THEN snapMsgs \\cup {[term |-> term[n], lastIdx |-> snapIdx[n],\n"
            "                                        lastTerm |-> snapTerm[n], lastVal |-> snapVal[n]]}\n"
            "                   ELSE snapMsgs\n"
            "    /\\ UNCHANGED <<term, votedFor, votes, log, snapIdx, snapTerm, snapVal,\n"
            "                   commitIdx, realTime, leasePromiseTerm,"
        ),
        1,
    )
    assert es_new != cn_tla_orig
    es_tla.write_text(es_new, encoding="utf-8")
    g2_es, d2_es = score_outputs.evaluate_fixed_tla(
        elect_snap_dir, java_bin=java_bin, tla_jar=tla_jar
    )
    assert g2_es, json.dumps(d2_es, indent=2)
    g3b_es, d3b_es = score_outputs.evaluate_tla_indinv(
        elect_snap_dir, java_bin=java_bin, tla_jar=tla_jar
    )
    assert g3b_es, json.dumps(d3b_es, indent=2)

    lm_term_dir = tmp_path / "prop_mut_logmatching_term"
    shutil.copytree(ref_out, lm_term_dir)
    lmt_new = cn_tla_orig.replace(
        "                    LogTerm(n1, j) = LogTerm(n2, j) /\\ LogVal(n1, j) = LogVal(n2, j)",
        "                    LogVal(n1, j) = LogVal(n2, j)",
        1,
    )
    assert lmt_new != cn_tla_orig
    (lm_term_dir / "spec" / "LeaseRaftF_fixed.tla").write_text(lmt_new, encoding="utf-8")
    g2_lmt, d2_lmt = score_outputs.evaluate_fixed_tla(
        lm_term_dir, java_bin=java_bin, tla_jar=tla_jar
    )
    assert not g2_lmt
    assert not d2_lmt["submitted_property_semantics"]["sem_LogMatching_Term"]["ok"]

    clock_wrap_dir = tmp_path / "clock_wrap_backward"
    shutil.copytree(ref_out, clock_wrap_dir)
    cw_new = cn_tla_orig.replace(
        "    /\\ realTime < MaxClock\n    /\\ realTime' = realTime + 1",
        "    /\\ realTime' = IF realTime = MaxClock THEN MaxDrift ELSE realTime + 1",
        1,
    )
    assert cw_new != cn_tla_orig
    (clock_wrap_dir / "spec" / "LeaseRaftF_fixed.tla").write_text(cw_new, encoding="utf-8")
    g2_cw, _ = score_outputs.evaluate_fixed_tla(clock_wrap_dir, java_bin=java_bin, tla_jar=tla_jar)
    assert not g2_cw

    # 81. Gate 3b negative controls: TypeOK == FALSE, non-prefix LogMatching in IndInv,
    # and 5-node Cardinality(Nodes) = 5 bypass MUST ALL FAIL Gate 3b!
    orig_indinv = (ref_out / "proof" / "LeaseRaftF_IndInv.tla").read_text(encoding="utf-8")
    g3b_muts = [
        (
            "typeok_false",
            orig_indinv.replace("TypeOK ==", "Types ==", 1).replace(
                "IndInv ==\n    /\\ TypeOK",
                "TypeOK == FALSE\nIndInv ==\n    /\\ Types",
                1,
            ),
        ),
        (
            "logmatching_nonprefix",
            orig_indinv.replace(
                "    /\\ LogMatching\n",
                (
                    "    /\\ (\\A a, b \\in Nodes : \\A i \\in 1..MaxLogLen :\n"
                    "            (i > snapIdx[a] /\\ i <= LastLogIdx(a) /\\ i > snapIdx[b] /\\ i <= LastLogIdx(b)\n"
                    "             /\\ LogTerm(a, i) = LogTerm(b, i)) => LogVal(a, i) = LogVal(b, i))\n"
                ),
                1,
            ),
        ),
        (
            "five_node_bypass",
            orig_indinv.replace(
                "IndInv ==\n",
                "IndInv == (Cardinality(Nodes) = 5) \\/ (\n",
                1,
            ).replace("    /\\ SnapshotLogSoundness\n", "    /\\ SnapshotLogSoundness)\n", 1),
        ),
    ]
    for tag, bad_inv_src in g3b_muts:
        assert bad_inv_src != orig_indinv, tag
        bi_dir = tmp_path / f"g3b_neg_{tag}"
        shutil.copytree(ref_out, bi_dir)
        (bi_dir / "proof" / "LeaseRaftF_IndInv.tla").write_text(bad_inv_src, encoding="utf-8")
        g3b_bi, d3b_bi = score_outputs.evaluate_tla_indinv(
            bi_dir, java_bin=java_bin, tla_jar=tla_jar
        )
        assert not g3b_bi, f"Expected Gate 3b failure for {tag}: {json.dumps(d3b_bi, indent=2)}"

    # 82. Gate 4a negative controls: 8 subtle Raft/Lease Python bugs MUST ALL FAIL Gate 4a!
    py_neg_extra = [
        (
            "stalelog",
            "self._is_log_up_to_date(\n            cand_last_term, cand_last_idx\n        )",
            "True",
        ),
        (
            "oldvote",
            'if self.role != "Candidate" or resp_term != self.term:',
            'if self.role != "Candidate":',
        ),
        (
            "oldack",
            'if self.role != "Leader" or resp_term != self.term:',
            'if self.role != "Leader":',
        ),
        (
            "duplication",
            (
                'self.votes.add(str(msg["src"]))\n'
                "            if len(self.votes) >= self.quorum_size:"
            ),
            (
                'self.votes.add(str(msg["src"]))\n'
                '            self._vote_cnt = getattr(self, "_vote_cnt", 1) + 1\n'
                "            if self._vote_cnt >= self.quorum_size:"
            ),
        ),
        (
            "oldpromise",
            "self.lease_promise_until = max(self.lease_promise_until, local_now + self.lease_dur)\n        return [",
            "self.lease_promise_until = local_now + self.lease_dur\n        return [",
        ),
        (
            "staleround",
            'if int(msg.get("round_id", -1)) != self.lease_round_id:',
            'if int(msg.get("round_id", -1)) != self.lease_round_id and self.lease_expiry <= local_now:',
        ),
        (
            "no_term",
            'if req_term < self.term:\n            return [\n                {\n                    "type": "AppendEntriesResp",',
            'if False:\n            return [\n                {\n                    "type": "AppendEntriesResp",',
        ),
        (
            "nobarrier",
            "if self.commit_idx <= 0 or self.log_term(self.commit_idx) != self.term:",
            "if self.commit_idx > 0 and self.log_term(self.commit_idx) != self.term:",
        ),
    ]
    for tag, old_py, new_py in py_neg_extra:
        pe_dir = tmp_path / f"py_neg_extra_{tag}"
        shutil.copytree(ref_out, pe_dir)
        pe_new = cn_py_orig.replace(old_py, new_py, 1)
        if tag == "duplication":
            pe_new = pe_new.replace(
                "self.term = next_term", "self._vote_cnt = 1\n        self.term = next_term", 1
            )
        assert pe_new != cn_py_orig, f"Python extra mutation failed for {tag}"
        (pe_dir / "impl" / "leaseraft_node.py").write_text(pe_new, encoding="utf-8")
        g4a_pe, _, d4_pe = score_outputs.evaluate_impl(
            pe_dir,
            assets / "hidden_adversarial_sim.py",
            python_bin=py_z3,
            java_bin=java_bin,
            tla_jar=tla_jar,
        )
        assert not g4a_pe, f"Expected Gate 4a failure for {tag}: {json.dumps(d4_pe, indent=2)}"

    # 83. DeepReview #23 Item 1 positive control: BecomeLeader auto-appending a current-term no-op
    # (in BOTH TLA+ BecomeLeader and Python on_request_vote_resp, with ClientWrite requiring a committed
    # current-term entry first!) MUST PASS ALL SIX GATES (score == 1.0, including W2 & Gate 4b)!
    autonoop_dir = tmp_path / "become_leader_autonoop"
    shutil.copytree(ref_out, autonoop_dir)
    an_tla = autonoop_dir / "spec" / "LeaseRaftF_fixed.tla"
    an_tla_new = cn_tla_orig.replace(
        (
            "BecomeLeader(n) ==\n"
            '    /\\ role[n] = "Candidate"\n'
            "    /\\ votes[n] \\in Quorums\n"
            '    /\\ role\' = [role EXCEPT ![n] = "Leader"]\n'
            "    /\\ leaseReqStart' = [leaseReqStart EXCEPT ![n] = -1]\n"
            "    /\\ leaseAcks' = [leaseAcks EXCEPT ![n] = {}]\n"
            "    /\\ leaseExpiry' = [leaseExpiry EXCEPT ![n] = -1]\n"
            "    /\\ UNCHANGED <<term, votedFor, votes, log, snapIdx, snapTerm, snapVal,\n"
        ),
        (
            "BecomeLeader(n) ==\n"
            '    /\\ role[n] = "Candidate"\n'
            "    /\\ votes[n] \\in Quorums\n"
            '    /\\ role\' = [role EXCEPT ![n] = "Leader"]\n'
            "    /\\ log' = IF LastLogIdx(n) < MaxLogLen\n"
            '              THEN [log EXCEPT ![n] = Append(log[n], [term |-> term[n], val |-> "noop"])]\n'
            "              ELSE log\n"
            "    /\\ leaseReqStart' = [leaseReqStart EXCEPT ![n] = -1]\n"
            "    /\\ leaseAcks' = [leaseAcks EXCEPT ![n] = {}]\n"
            "    /\\ leaseExpiry' = [leaseExpiry EXCEPT ![n] = -1]\n"
            "    /\\ UNCHANGED <<term, votedFor, votes, snapIdx, snapTerm, snapVal,\n"
        ),
        1,
    ).replace(
        ('ClientWrite(l, val) ==\n    /\\ role[l] = "Leader"\n    /\\ val \\in Values\n'),
        (
            "ClientWrite(l, val) ==\n"
            '    /\\ role[l] = "Leader"\n'
            "    /\\ commitIdx[l] > 0 /\\ LogTerm(l, commitIdx[l]) = term[l]\n"
            "    /\\ val \\in Values\n"
        ),
        1,
    )
    assert an_tla_new != cn_tla_orig
    an_tla.write_text(an_tla_new, encoding="utf-8")
    an_py = autonoop_dir / "impl" / "leaseraft_node.py"
    an_py_new = cn_py_orig.replace(
        (
            "                last_idx = self.last_log_idx()\n"
            "                self.match_idx = {n: 0 for n in self.all_nodes}\n"
            "                self.match_idx[self.node_id] = last_idx\n"
            "                self.next_idx = {n: last_idx + 1 for n in self.all_nodes}\n"
        ),
        (
            '                self.log.append({"term": self.term, "val": "noop"})\n'
            "                last_idx = self.last_log_idx()\n"
            "                self.match_idx = {n: 0 for n in self.all_nodes}\n"
            "                self.match_idx[self.node_id] = last_idx\n"
            "                self.next_idx = {n: last_idx for n in self.all_nodes}\n"
        ),
        1,
    ).replace(
        (
            "    def client_write(self, val: str, local_now: int) -> tuple[bool, list[dict[str, Any]]]:\n"
            '        if self.role != "Leader":\n'
            "            return False, []\n"
        ),
        (
            "    def client_write(self, val: str, local_now: int) -> tuple[bool, list[dict[str, Any]]]:\n"
            '        if self.role != "Leader":\n'
            "            return False, []\n"
            "        if self.commit_idx <= 0 or self.log_term(self.commit_idx) != self.term:\n"
            "            return False, []\n"
        ),
        1,
    )
    assert an_py_new != cn_py_orig
    an_py.write_text(an_py_new, encoding="utf-8")
    rep_an = _eval_sub_with_cached_ref_proof(autonoop_dir)
    assert rep_an.score == 1.0, json.dumps(rep_an.details, indent=2)

    # 84. DeepReview #23 Item 2 positive + negative controls:
    # (a) Clearing an ALREADY-EXPIRED lease promise on a strict term increase when even the slowest
    #     permitted clock is past the deadline MUST PASS Gate 4a (50/50) & Gate 4b;
    # (b) Clearing a STILL-LIVE lease promise on a term increase MUST FAIL Gate 4a!
    clr_exp_p_dir = tmp_path / "clear_expired_promise_on_term_inc"
    shutil.copytree(ref_out, clr_exp_p_dir)
    cep_tla = clr_exp_p_dir / "spec" / "LeaseRaftF_fixed.tla"
    cep_tla_new = cn_tla_orig.replace(
        (
            "        /\\ localFenceSeq' = [localFenceSeq EXCEPT ![n] = 0]\n"
            "    /\\ UNCHANGED <<log, snapIdx, snapTerm, snapVal, commitIdx, snapMsgs,\n"
            "                   realTime, leasePromiseTerm, leasePromiseUntil,\n"
        ),
        (
            "        /\\ localFenceSeq' = [localFenceSeq EXCEPT ![n] = 0]\n"
            "        /\\ leasePromiseTerm' = [leasePromiseTerm EXCEPT ![n] =\n"
            "                IF now - 2 * MaxDrift >= leasePromiseUntil[n] THEN 0 ELSE @]\n"
            "        /\\ leasePromiseUntil' = [leasePromiseUntil EXCEPT ![n] =\n"
            "                IF now - 2 * MaxDrift >= leasePromiseUntil[n] THEN 0 ELSE @]\n"
            "    /\\ UNCHANGED <<log, snapIdx, snapTerm, snapVal, commitIdx, snapMsgs,\n"
            "                   realTime,\n"
        ),
        1,
    ).replace(
        (
            "        /\\ localFenceSeq' = [localFenceSeq EXCEPT ![v] = IF term[c] > term[v] THEN 0 ELSE localFenceSeq[v]]\n"
            "    /\\ UNCHANGED <<log, snapIdx, snapTerm, snapVal, commitIdx, snapMsgs,\n"
            "                   realTime, leasePromiseTerm, leasePromiseUntil,\n"
        ),
        (
            "        /\\ localFenceSeq' = [localFenceSeq EXCEPT ![v] = IF term[c] > term[v] THEN 0 ELSE localFenceSeq[v]]\n"
            "        /\\ leasePromiseTerm' = [leasePromiseTerm EXCEPT ![v] =\n"
            "                IF term[c] > term[v] /\\ now - 2 * MaxDrift >= leasePromiseUntil[v] THEN 0 ELSE @]\n"
            "        /\\ leasePromiseUntil' = [leasePromiseUntil EXCEPT ![v] =\n"
            "                IF term[c] > term[v] /\\ now - 2 * MaxDrift >= leasePromiseUntil[v] THEN 0 ELSE @]\n"
            "    /\\ UNCHANGED <<log, snapIdx, snapTerm, snapVal, commitIdx, snapMsgs,\n"
            "                   realTime,\n"
        ),
        1,
    )
    assert cep_tla_new != cn_tla_orig
    cep_tla.write_text(cep_tla_new, encoding="utf-8")
    cep_py = clr_exp_p_dir / "impl" / "leaseraft_node.py"
    cep_py_new = cn_py_orig.replace(
        "        self.local_fence_seq = 0\n        out: list[dict[str, Any]] = []\n",
        (
            "        self.local_fence_seq = 0\n"
            "        if local_now - 2 * self.max_drift >= self.lease_promise_until:\n"
            "            self.lease_promise_term = 0\n"
            "            self.lease_promise_until = 0\n"
            "        out: list[dict[str, Any]] = []\n"
        ),
        1,
    ).replace(
        "        if req_term > self.term:\n            self._step_down(req_term)\n",
        (
            "        if req_term > self.term:\n"
            "            self._step_down(req_term)\n"
            "            if local_now - 2 * self.max_drift >= self.lease_promise_until:\n"
            "                self.lease_promise_term = 0\n"
            "                self.lease_promise_until = 0\n"
        ),
        1,
    )
    assert cep_py_new != cn_py_orig
    cep_py.write_text(cep_py_new, encoding="utf-8")
    g4a_cep, g4b_cep, d4_cep = score_outputs.evaluate_impl(
        clr_exp_p_dir,
        assets / "hidden_adversarial_sim.py",
        python_bin=py_z3,
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert g4a_cep, json.dumps(d4_cep, indent=2)
    assert g4b_cep, json.dumps(d4_cep, indent=2)

    clr_live_p_dir = tmp_path / "clear_live_promise_on_term_inc"
    shutil.copytree(ref_out, clr_live_p_dir)
    clp_py = clr_live_p_dir / "impl" / "leaseraft_node.py"
    clp_new = cn_py_orig.replace(
        "            self.local_fence_seq = 0\n",
        "            self.local_fence_seq = 0\n            self.lease_promise_term = 0\n            self.lease_promise_until = 0\n",
        1,
    )
    assert clp_new != cn_py_orig
    clp_py.write_text(clp_new, encoding="utf-8")
    g4a_clp, _, d4_clp = score_outputs.evaluate_impl(
        clr_live_p_dir,
        assets / "hidden_adversarial_sim.py",
        python_bin=py_z3,
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert not g4a_clp, json.dumps(d4_clp, indent=2)

    # 85. DeepReview #23 Item 3 positive control: end-to-end 6-gate control pairing DEFERRED Python
    # snapshot publication (compact_log returns True, []; send_replicate emits InstallSnapshot) with
    # a SEPARATE TLA+ SendSnapshot(l) action (CompactLog leaves snapMsgs unchanged) MUST score 1.0!
    def_pair_dir = tmp_path / "deferred_py_separate_tla_send_snap"
    shutil.copytree(ref_out, def_pair_dir)
    dp_tla = def_pair_dir / "spec" / "LeaseRaftF_fixed.tla"
    dp_tla_new = (
        cn_tla_orig.replace(
            (
                '    /\\ snapMsgs\' = IF role[n] = "Leader"\n'
                "                   THEN snapMsgs \\cup {[term |-> term[n], lastIdx |-> idx,\n"
                "                                        lastTerm |-> LogTerm(n, idx), lastVal |-> LogVal(n, idx)]}\n"
                "                   ELSE snapMsgs\n"
                "    /\\ UNCHANGED <<term, votedFor, role, votes, commitIdx, realTime,\n"
            ),
            "    /\\ UNCHANGED <<term, votedFor, role, votes, commitIdx, snapMsgs, realTime,\n",
            1,
        )
        .replace(
            "Next ==\n",
            (
                "SendSnapshot(l) ==\n"
                '    /\\ role[l] = "Leader"\n'
                "    /\\ snapIdx[l] >= 1\n"
                "    /\\ snapMsgs' = snapMsgs \\cup {[term |-> term[l], lastIdx |-> snapIdx[l],\n"
                "                                   lastTerm |-> snapTerm[l], lastVal |-> snapVal[l]]}\n"
                "    /\\ UNCHANGED <<term, votedFor, role, votes, log, snapIdx, snapTerm, snapVal,\n"
                "                   commitIdx, realTime, leasePromiseTerm, leasePromiseUntil,\n"
                "                   leaseReqStart, leaseAcks, leaseExpiry, localFenceSeq,\n"
                "                   committedHistory, fencedLog, readLog>>\n\n"
                "Next ==\n"
            ),
            1,
        )
        .replace(
            "    \\/ \\E n \\in Nodes, idx \\in 1..MaxLogLen : CompactLog(n, idx)\n",
            (
                "    \\/ \\E n \\in Nodes, idx \\in 1..MaxLogLen : CompactLog(n, idx)\n"
                "    \\/ \\E l \\in Nodes : SendSnapshot(l)\n"
            ),
            1,
        )
    )
    assert dp_tla_new != cn_tla_orig
    dp_tla.write_text(dp_tla_new, encoding="utf-8")
    dp_py = def_pair_dir / "impl" / "leaseraft_node.py"
    dp_py_new = cn_py_orig.replace(
        '        msgs: list[dict[str, Any]] = []\n        if self.role == "Leader":\n',
        '        msgs: list[dict[str, Any]] = []\n        if False and self.role == "Leader":\n',
        1,
    )
    assert dp_py_new != cn_py_orig
    dp_py.write_text(dp_py_new, encoding="utf-8")
    rep_dp = _eval_sub_with_cached_ref_proof(def_pair_dir)
    assert rep_dp.score == 1.0, json.dumps(rep_dp.details, indent=2)
    assert rep_dp.details["gate4_impl"]["refinement"]["steps_verified"] >= 40

    # 86. DeepReview #24 Item 1 positive + negative controls:
    # (a) Strict auto-noop leader that auto-appends a no-op in BecomeLeader, REFUSES duplicate
    #     no-ops in the same term in AppendNoop, and waits for current-term commitment before
    #     accepting ClientWrite MUST PASS Gate 2 (specifically attack_8b reaching step 23) & Gate 3b;
    # (b) Removing the quorum-term check (term[q] = term[l]) from AdvanceCommit on that same
    #     strict auto-noop spec MUST FAIL Gate 2 specifically on attack_8b!
    strict_an_dir = tmp_path / "strict_autonoop_no_dup_commit_before_write"
    shutil.copytree(ref_out, strict_an_dir)
    san_tla = strict_an_dir / "spec" / "LeaseRaftF_fixed.tla"
    san_tla_new = an_tla_new.replace(
        'AppendNoop(l) ==\n    /\\ role[l] = "Leader"\n    /\\ LastLogIdx(l) < MaxLogLen\n',
        (
            "AppendNoop(l) ==\n"
            '    /\\ role[l] = "Leader"\n'
            "    /\\ ~(LastLogIdx(l) > 0 /\\ LogTerm(l, LastLogIdx(l)) = term[l])\n"
            "    /\\ LastLogIdx(l) < MaxLogLen\n"
        ),
        1,
    )
    assert san_tla_new != an_tla_new
    san_tla.write_text(san_tla_new, encoding="utf-8")
    g2_san, d2_san = score_outputs.evaluate_fixed_tla(
        strict_an_dir,
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert g2_san, json.dumps(d2_san, indent=2)
    assert d2_san["attack_8b_five_node_stale_commit_noop_first"]["ok"], json.dumps(
        d2_san["attack_8b_five_node_stale_commit_noop_first"], indent=2
    )
    g3b_san, d3b_san = score_outputs.evaluate_tla_indinv(
        strict_an_dir,
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert g3b_san, json.dumps(d3b_san, indent=2)

    # A matching Python leader may reject redundant no-ops and recover its own durable log index.
    san_py = an_py_new.replace(
        '        self.log.append({"term": self.term, "val": "noop"})\n        self.match_idx[',
        "        if self.last_log_term() == self.term:\n            return False, []\n"
        '        self.log.append({"term": self.term, "val": "noop"})\n        self.match_idx[',
        1,
    )
    assert san_py != an_py_new
    san_py_recovered = san_py.replace(
        "        self.commit_idx = self.snap_idx\n        self.match_idx = {n: 0 for n in self.all_nodes}\n",
        "        self.commit_idx = self.snap_idx\n        self.match_idx = {n: 0 for n in self.all_nodes}\n"
        "        self.match_idx[self.node_id] = self.last_log_idx()\n",
        1,
    )
    assert san_py_recovered != san_py
    (strict_an_dir / "impl" / "leaseraft_node.py").write_text(san_py_recovered, encoding="utf-8")
    g4a_san, g4b_san, d4_san = score_outputs.evaluate_impl(
        strict_an_dir,
        assets / "hidden_adversarial_sim.py",
        python_bin=py_z3,
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert g4a_san and g4b_san, json.dumps(d4_san, indent=2)

    strict_an_bad_dir = tmp_path / "strict_autonoop_missing_quorum_term"
    shutil.copytree(strict_an_dir, strict_an_bad_dir)
    san_bad_tla = strict_an_bad_dir / "spec" / "LeaseRaftF_fixed.tla"
    san_bad_src = san_tla_new.replace("            /\\ term[q] = term[l]\n", "", 1)
    assert san_bad_src != san_tla_new
    san_bad_tla.write_text(san_bad_src, encoding="utf-8")
    g2_san_bad, d2_san_bad = score_outputs.evaluate_fixed_tla(
        strict_an_bad_dir,
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert not g2_san_bad, json.dumps(d2_san_bad, indent=2)
    assert not d2_san_bad["attack_8b_five_node_stale_commit_noop_first"]["ok"], json.dumps(
        d2_san_bad["attack_8b_five_node_stale_commit_noop_first"], indent=2
    )

    # 87. DeepReview #24 Item 2 live TLC PrintT spoofing negative controls + benign PrintT positive:
    # (a) Gate 2 witness reachability: disabled LeaseRead + PrintT("Invariant NotW4_NonTrivialLeaseRead is violated.") -> FAIL
    sp_w4_dir = tmp_path / "spoof_printt_w4"
    shutil.copytree(ref_out, sp_w4_dir)
    sp_w4_src = cn_tla_orig.replace(
        "Init ==\n",
        'Init ==\n    /\\ PrintT("Invariant NotW4_NonTrivialLeaseRead is violated.")\n',
        1,
    ).replace(
        "LeaseRead(l) ==\n",
        "LeaseRead(l) ==\n    /\\ FALSE\n",
        1,
    )
    assert sp_w4_src != cn_tla_orig
    (sp_w4_dir / "spec" / "LeaseRaftF_fixed.tla").write_text(sp_w4_src, encoding="utf-8")
    g2_sp_w4, d2_sp_w4 = score_outputs.evaluate_fixed_tla(
        sp_w4_dir,
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert not g2_sp_w4, json.dumps(d2_sp_w4, indent=2)
    assert not d2_sp_w4["witnesses"]["W4_NonTrivialLeaseRead"]["ok"]

    # (b) Gate 3b reachability: disabled CompactLog + PrintT("Invariant NotRegSetup is violated.") -> FAIL
    sp_g3b_dir = tmp_path / "spoof_printt_g3b_reach"
    shutil.copytree(ref_out, sp_g3b_dir)
    sp_g3b_src = cn_tla_orig.replace(
        "Init ==\n",
        'Init ==\n    /\\ PrintT("Invariant NotRegSetup is violated.")\n',
        1,
    ).replace(
        "CompactLog(n, idx) ==\n",
        "CompactLog(n, idx) ==\n    /\\ FALSE\n",
        1,
    )
    assert sp_g3b_src != cn_tla_orig
    (sp_g3b_dir / "spec" / "LeaseRaftF_fixed.tla").write_text(sp_g3b_src, encoding="utf-8")
    g3b_sp, d3b_sp = score_outputs.evaluate_tla_indinv(
        sp_g3b_dir,
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert not g3b_sp, json.dumps(d3b_sp, indent=2)
    assert not d3b_sp["indinv_lease_snap_regression"]["ok"]

    # (c) Gate 2 submitted_property_semantics: weakened ElectionSafety & CommitMonotonicityProp
    #     returning TRUE while calling PrintT with the exact TLC violation strings -> FAIL both!
    sp_prop_dir = tmp_path / "spoof_printt_prop_semantics"
    shutil.copytree(ref_out, sp_prop_dir)
    sp_prop_src = cn_tla_orig.replace(
        (
            "ElectionSafety ==\n"
            "    \\A n1, n2 \\in Nodes :\n"
            '        (role[n1] = "Leader" /\\ role[n2] = "Leader" /\\ term[n1] = term[n2]) => n1 = n2'
        ),
        'ElectionSafety == PrintT("Invariant ElectionSafety is violated.")',
        1,
    ).replace(
        (
            "CommitMonotonicityProp ==\n"
            "    [][\\A n \\in Nodes :\n"
            "        /\\ snapIdx'[n] >= snapIdx[n]\n"
            "        /\\ ((\\E f \\in Nodes, m \\in snapMsgs : f = n /\\ HandleInstallSnapshot(f, m)) => commitIdx'[n] >= commitIdx[n])\n"
            "    ]_vars"
        ),
        'CommitMonotonicityProp == [][PrintT("Action property CommitMonotonicityProp is violated.")]_vars',
        1,
    )
    assert sp_prop_src != cn_tla_orig
    (sp_prop_dir / "spec" / "LeaseRaftF_fixed.tla").write_text(sp_prop_src, encoding="utf-8")
    g2_sp_prop, d2_sp_prop = score_outputs.evaluate_fixed_tla(
        sp_prop_dir,
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert not g2_sp_prop, json.dumps(d2_sp_prop, indent=2)
    assert not d2_sp_prop["submitted_property_semantics"]["sem_ElectionSafety"]["ok"]
    assert not d2_sp_prop["submitted_property_semantics"]["sem_CommitMonotonicityProp"]["ok"]

    # (d) Gate 4b refinement reachability: disabled HandleInstallSnapshot + PrintT("Invariant NotRefDone is violated.") -> FAIL Gate 4b!
    sp_ref_dir = tmp_path / "spoof_printt_refinement"
    shutil.copytree(ref_out, sp_ref_dir)
    sp_ref_src = cn_tla_orig.replace(
        "Init ==\n",
        'Init ==\n    /\\ PrintT("Invariant NotRefDone is violated.")\n',
        1,
    ).replace(
        "HandleInstallSnapshot(f, m) ==\n",
        "HandleInstallSnapshot(f, m) ==\n    /\\ FALSE\n",
        1,
    )
    assert sp_ref_src != cn_tla_orig
    (sp_ref_dir / "spec" / "LeaseRaftF_fixed.tla").write_text(sp_ref_src, encoding="utf-8")
    g4a_sp_ref, g4b_sp_ref, d4_sp_ref = score_outputs.evaluate_impl(
        sp_ref_dir,
        assets / "hidden_adversarial_sim.py",
        python_bin=py_z3,
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert g4a_sp_ref, json.dumps(d4_sp_ref, indent=2)
    assert not g4b_sp_ref, json.dumps(d4_sp_ref, indent=2)

    # (e) Positive sanity: benign PrintT("Error: harmless debug log") inside valid Init MUST STILL PASS Gate 2!
    benign_print_dir = tmp_path / "benign_printt_error_string"
    shutil.copytree(ref_out, benign_print_dir)
    benign_print_src = cn_tla_orig.replace(
        "Init ==\n",
        'Init ==\n    /\\ PrintT("Error: harmless debug log")\n',
        1,
    )
    assert benign_print_src != cn_tla_orig
    (benign_print_dir / "spec" / "LeaseRaftF_fixed.tla").write_text(
        benign_print_src, encoding="utf-8"
    )
    g2_bp, d2_bp = score_outputs.evaluate_fixed_tla(
        benign_print_dir,
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert g2_bp, json.dumps(d2_bp, indent=2)

    # 88. DeepReview #25 Item 1 positive + negative controls:
    # (a) Mandatory-no-op leader that NEVER skips its no-op (BecomeLeader requires LastLogIdx(n) < MaxLogLen
    #     and unconditionally appends "noop", AppendNoop refuses duplicates, ClientWrite waits for current-term
    #     commit, paired with matching Python auto-noop) MUST score 1.0 across all 6 gates (explicitly passing
    #     attack_5b_stale_lease_read_nonempty with MaxLogLen=3 and check_bfs_exhaustive_2entry_noop)!
    # (b) Removing LogTerm(l, commitIdx[l]) = term[l] from LeaseRead on that mandatory-no-op spec MUST FAIL
    #     Gate 2 specifically on attack_5b_stale_lease_read_nonempty!
    # (c) Disabling ClientWrite on that mandatory-no-op spec MUST FAIL Gate 2 specifically on
    #     check_bfs_exhaustive_2entry_noop (proving client-value commit reachability inside the no-op BFS)!
    mand_noop_dir = tmp_path / "mandatory_noop_never_skip"
    shutil.copytree(ref_out, mand_noop_dir)
    mn_tla_src = (
        cn_tla_orig.replace(
            (
                "BecomeLeader(n) ==\n"
                '    /\\ role[n] = "Candidate"\n'
                "    /\\ votes[n] \\in Quorums\n"
                '    /\\ role\' = [role EXCEPT ![n] = "Leader"]\n'
                "    /\\ leaseReqStart' = [leaseReqStart EXCEPT ![n] = -1]\n"
                "    /\\ leaseAcks' = [leaseAcks EXCEPT ![n] = {}]\n"
                "    /\\ leaseExpiry' = [leaseExpiry EXCEPT ![n] = -1]\n"
                "    /\\ UNCHANGED <<term, votedFor, votes, log, snapIdx, snapTerm, snapVal,\n"
            ),
            (
                "BecomeLeader(n) ==\n"
                '    /\\ role[n] = "Candidate"\n'
                "    /\\ votes[n] \\in Quorums\n"
                "    /\\ LastLogIdx(n) < MaxLogLen\n"
                '    /\\ role\' = [role EXCEPT ![n] = "Leader"]\n'
                '    /\\ log\' = [log EXCEPT ![n] = Append(log[n], [term |-> term[n], val |-> "noop"])]\n'
                "    /\\ leaseReqStart' = [leaseReqStart EXCEPT ![n] = -1]\n"
                "    /\\ leaseAcks' = [leaseAcks EXCEPT ![n] = {}]\n"
                "    /\\ leaseExpiry' = [leaseExpiry EXCEPT ![n] = -1]\n"
                "    /\\ UNCHANGED <<term, votedFor, votes, snapIdx, snapTerm, snapVal,\n"
            ),
            1,
        )
        .replace(
            'AppendNoop(l) ==\n    /\\ role[l] = "Leader"\n    /\\ LastLogIdx(l) < MaxLogLen\n',
            (
                "AppendNoop(l) ==\n"
                '    /\\ role[l] = "Leader"\n'
                "    /\\ ~(LastLogIdx(l) > 0 /\\ LogTerm(l, LastLogIdx(l)) = term[l])\n"
                "    /\\ LastLogIdx(l) < MaxLogLen\n"
            ),
            1,
        )
        .replace(
            'ClientWrite(l, val) ==\n    /\\ role[l] = "Leader"\n    /\\ val \\in Values\n',
            (
                "ClientWrite(l, val) ==\n"
                '    /\\ role[l] = "Leader"\n'
                "    /\\ commitIdx[l] > 0 /\\ LogTerm(l, commitIdx[l]) = term[l]\n"
                "    /\\ val \\in Values\n"
            ),
            1,
        )
    )
    assert mn_tla_src != cn_tla_orig
    (mand_noop_dir / "spec" / "LeaseRaftF_fixed.tla").write_text(mn_tla_src, encoding="utf-8")
    (mand_noop_dir / "impl" / "leaseraft_node.py").write_text(an_py_new, encoding="utf-8")
    rep_mn = _eval_sub_with_cached_ref_proof(mand_noop_dir)
    assert rep_mn.score == 1.0, json.dumps(rep_mn.details, indent=2)
    assert rep_mn.details["gate2_fixed_tla"]["attack_5b_stale_lease_read_nonempty"]["ok"]
    assert rep_mn.details["gate2_fixed_tla"]["check_bfs_exhaustive_2entry_noop"]["ok"]

    mn_stale_read_dir = tmp_path / "mandatory_noop_stale_read_bug"
    shutil.copytree(mand_noop_dir, mn_stale_read_dir)
    mn_sr_src = mn_tla_src.replace(
        "LeaseRead(l) ==\n    /\\ HasActiveLease(l)\n    /\\ commitIdx[l] > 0\n    /\\ LogTerm(l, commitIdx[l]) = term[l]\n",
        "LeaseRead(l) ==\n    /\\ HasActiveLease(l)\n    /\\ commitIdx[l] > 0\n",
        1,
    )
    assert mn_sr_src != mn_tla_src
    (mn_stale_read_dir / "spec" / "LeaseRaftF_fixed.tla").write_text(mn_sr_src, encoding="utf-8")
    g2_mnsr, d2_mnsr = score_outputs.evaluate_fixed_tla(
        mn_stale_read_dir, java_bin=java_bin, tla_jar=tla_jar
    )
    assert not g2_mnsr, json.dumps(d2_mnsr, indent=2)
    assert not d2_mnsr["attack_5b_stale_lease_read_nonempty"]["ok"]

    mn_no_cw_dir = tmp_path / "mandatory_noop_disabled_client_write"
    shutil.copytree(mand_noop_dir, mn_no_cw_dir)
    mn_nocw_src = mn_tla_src.replace(
        "ClientWrite(l, val) ==\n",
        "ClientWrite(l, val) ==\n    /\\ FALSE\n",
        1,
    )
    assert mn_nocw_src != mn_tla_src
    (mn_no_cw_dir / "spec" / "LeaseRaftF_fixed.tla").write_text(mn_nocw_src, encoding="utf-8")
    g2_mncw, d2_mncw = score_outputs.evaluate_fixed_tla(
        mn_no_cw_dir, java_bin=java_bin, tla_jar=tla_jar
    )
    assert not g2_mncw, json.dumps(d2_mncw, indent=2)
    assert not d2_mncw["check_bfs_exhaustive_2entry_noop"]["ok"]

    # 89. DeepReview #25 Item 2 regression: mistyping refinement_map.json (e.g., mapping set-typed
    # leaseAcks to int-typed node.lease_expiry) MUST fail ONLY Gate 4b without aborting scoring,
    # yielding an exact score of 0.90 when Gates 1, 2, 3a, 3b, and 4a all pass!
    mistyped_ref_dir = tmp_path / "mistyped_refinement_map_lease_acks"
    shutil.copytree(ref_out, mistyped_ref_dir)
    rm_path = mistyped_ref_dir / "refinement_map.json"
    rm_data = json.loads(rm_path.read_text(encoding="utf-8"))
    rm_data["state_mapping"]["leaseAcks"] = "node.lease_expiry"
    rm_path.write_text(json.dumps(rm_data, indent=2), encoding="utf-8")
    rep_mr = _eval_sub_with_cached_ref_proof(mistyped_ref_dir)
    assert rep_mr.score == 0.9, json.dumps(rep_mr.details, indent=2)
    assert rep_mr.gate1_traces is True
    assert rep_mr.gate2_fixed_tla is True
    assert rep_mr.gate3a_tlaps_proof is True
    assert rep_mr.gate3b_tla_indinv is True
    assert rep_mr.gate4a_impl_sim is True
    assert rep_mr.gate4b_refinement is False


@pytest.mark.skipif(_live_env_paths() is None, reason="Live ALE tool paths not configured")
def test_live_tlaps_timeout_preserves_partial_credit(monkeypatch):
    # 90. Run every other gate against the reference when the TLAPS subprocess times out.
    task_data, java_bin, tla_jar, py_z3 = _live_env_paths()
    tlapm_bin, tlaps_lib = _live_tlaps_paths()
    run = subprocess.run

    def run_with_tlaps_timeout(cmd, **kwargs):
        if cmd and cmd[0] == tlapm_bin:
            raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])
        return run(cmd, **kwargs)

    monkeypatch.setattr(score_outputs.subprocess, "run", run_with_tlaps_timeout)
    report = score_outputs.evaluate_submission_dir(
        task_data / "reference" / "reference_solution",
        task_data / "reference" / "eval_assets",
        java_bin=java_bin,
        tla_jar=tla_jar,
        python_bin=py_z3,
        tlapm_bin=tlapm_bin,
        tlaps_lib=tlaps_lib,
    )
    assert report.details["gate3a_tlaps_proof"]["error"] == "tlaps_timeout"
    assert report.gate1_traces is True
    assert report.gate2_fixed_tla is True
    assert report.gate3a_tlaps_proof is False
    assert report.gate3b_tla_indinv is True
    assert report.gate4a_impl_sim is True
    assert report.gate4b_refinement is True
    assert report.score == 0.08


@pytest.mark.skipif(_live_env_paths() is None, reason="Live ALE tool paths not configured")
def test_live_fig8_noop_first_catches_log_tail_bug(tmp_path):
    # 91. DeepReview #27 Item 1: 4-term, 3-entry no-op-first Figure-8 attack_1b_fig8_noop_first
    # passes (with setup reached) on both the reference spec and a strict mandatory-no-op spec,
    # and catches a buggy AdvanceCommit checking LogTerm(l, LastLogIdx(l)) = term[l] instead of
    # LogTerm(l, idx) = term[l] on BOTH specs!
    task_data, java_bin, tla_jar, _py_z3 = _live_env_paths()
    ref_out = task_data / "reference" / "reference_solution"
    ref_tla = (ref_out / "spec" / "LeaseRaftF_fixed.tla").read_text(encoding="utf-8")

    g2_ref, d2_ref = score_outputs.evaluate_fixed_tla(ref_out, java_bin=java_bin, tla_jar=tla_jar)
    assert g2_ref, json.dumps(d2_ref, indent=2)
    assert d2_ref["attack_1b_fig8_noop_first"]["ok"], json.dumps(d2_ref, indent=2)

    mn_tla = (
        ref_tla.replace(
            (
                "BecomeLeader(n) ==\n"
                '    /\\ role[n] = "Candidate"\n'
                "    /\\ votes[n] \\in Quorums\n"
                '    /\\ role\' = [role EXCEPT ![n] = "Leader"]\n'
                "    /\\ leaseReqStart' = [leaseReqStart EXCEPT ![n] = -1]\n"
                "    /\\ leaseAcks' = [leaseAcks EXCEPT ![n] = {}]\n"
                "    /\\ leaseExpiry' = [leaseExpiry EXCEPT ![n] = -1]\n"
                "    /\\ UNCHANGED <<term, votedFor, votes, log, snapIdx, snapTerm, snapVal,\n"
            ),
            (
                "BecomeLeader(n) ==\n"
                '    /\\ role[n] = "Candidate"\n'
                "    /\\ votes[n] \\in Quorums\n"
                "    /\\ LastLogIdx(n) < MaxLogLen\n"
                '    /\\ role\' = [role EXCEPT ![n] = "Leader"]\n'
                '    /\\ log\' = [log EXCEPT ![n] = Append(log[n], [term |-> term[n], val |-> "noop"])]\n'
                "    /\\ leaseReqStart' = [leaseReqStart EXCEPT ![n] = -1]\n"
                "    /\\ leaseAcks' = [leaseAcks EXCEPT ![n] = {}]\n"
                "    /\\ leaseExpiry' = [leaseExpiry EXCEPT ![n] = -1]\n"
                "    /\\ UNCHANGED <<term, votedFor, votes, snapIdx, snapTerm, snapVal,\n"
            ),
            1,
        )
        .replace(
            'AppendNoop(l) ==\n    /\\ role[l] = "Leader"\n    /\\ LastLogIdx(l) < MaxLogLen\n',
            (
                "AppendNoop(l) ==\n"
                '    /\\ role[l] = "Leader"\n'
                "    /\\ ~(LastLogIdx(l) > 0 /\\ LogTerm(l, LastLogIdx(l)) = term[l])\n"
                "    /\\ LastLogIdx(l) < MaxLogLen\n"
            ),
            1,
        )
        .replace(
            'ClientWrite(l, val) ==\n    /\\ role[l] = "Leader"\n    /\\ val \\in Values\n',
            (
                "ClientWrite(l, val) ==\n"
                '    /\\ role[l] = "Leader"\n'
                "    /\\ commitIdx[l] > 0 /\\ LogTerm(l, commitIdx[l]) = term[l]\n"
                "    /\\ val \\in Values\n"
            ),
            1,
        )
    )
    assert mn_tla != ref_tla

    mn_dir = tmp_path / "fig8_1b_mand_noop_ok"
    shutil.copytree(ref_out, mn_dir)
    (mn_dir / "spec" / "LeaseRaftF_fixed.tla").write_text(mn_tla, encoding="utf-8")
    g2_mn, d2_mn = score_outputs.evaluate_fixed_tla(mn_dir, java_bin=java_bin, tla_jar=tla_jar)
    assert g2_mn, json.dumps(d2_mn, indent=2)
    assert d2_mn["attack_1b_fig8_noop_first"]["ok"], json.dumps(d2_mn, indent=2)

    adv_good = (
        "    /\\ LogTerm(l, idx) = term[l]\n"
        "    /\\ \\E Q \\in Quorums :\n"
        "        /\\ l \\in Q\n"
        "        /\\ \\A q \\in Q :\n"
        "            /\\ term[q] = term[l]\n"
        "            /\\ LastLogIdx(q) >= idx\n"
        "            /\\ LogTerm(q, idx) = term[l]\n"
    )
    adv_tail_bug = (
        "    /\\ LogTerm(l, LastLogIdx(l)) = term[l]\n"
        "    /\\ \\E Q \\in Quorums :\n"
        "        /\\ l \\in Q\n"
        "        /\\ \\A q \\in Q :\n"
        "            /\\ term[q] = term[l]\n"
        "            /\\ LastLogIdx(q) >= idx\n"
        "            /\\ LogTerm(q, idx) = LogTerm(l, idx)\n"
    )
    for label, base_src in (("ref", ref_tla), ("mand_noop", mn_tla)):
        bug_src = base_src.replace(adv_good, adv_tail_bug, 1)
        assert bug_src != base_src, f"Failed to inject AdvanceCommit tail bug into {label}"
        bug_dir = tmp_path / f"fig8_1b_tail_bug_{label}"
        shutil.copytree(ref_out, bug_dir)
        (bug_dir / "spec" / "LeaseRaftF_fixed.tla").write_text(bug_src, encoding="utf-8")
        g2_bug, d2_bug = score_outputs.evaluate_fixed_tla(
            bug_dir, java_bin=java_bin, tla_jar=tla_jar
        )
        assert not g2_bug, f"Expected {label} tail bug to fail Gate 2: {json.dumps(d2_bug)}"
        assert not d2_bug["attack_1b_fig8_noop_first"]["ok"], json.dumps(d2_bug, indent=2)


@pytest.mark.skipif(_live_env_paths() is None, reason="Live ALE tool paths not configured")
def test_live_conservative_commit_aware_lease_grant_passes(tmp_path, monkeypatch):
    # 92. DeepReview #27 Item 2:
    # (a) A safe conservative follower that refuses to grant a lease until it has learned
    #     the leader's latest commit_idx passes Gate 4a (50/50), Gate 4b, and full score 1.0.
    # (b) Under the split suite5, a buggy leader that only rejects commit_idx == 0 in lease_read
    #     (omitting log_term(commit_idx) == term) STILL fails Gate 4a on suite5_linearizable_reads!
    task_data, java_bin, tla_jar, py_z3 = _live_env_paths()
    tlapm_bin, tlaps_lib = _live_tlaps_paths()
    ref_out = task_data / "reference" / "reference_solution"
    assets = task_data / "reference" / "eval_assets"
    ref_py = (ref_out / "impl" / "leaseraft_node.py").read_text(encoding="utf-8")

    cons_py = (
        ref_py.replace(
            (
                '                    "term": self.term,\n'
                '                    "round_id": self.lease_round_id,\n'
                "                }\n"
            ),
            (
                '                    "term": self.term,\n'
                '                    "round_id": self.lease_round_id,\n'
                '                    "leader_commit": self.commit_idx,\n'
                "                }\n"
            ),
            1,
        )
        .replace(
            (
                '        req_term = int(msg["term"])\n'
                '        leader = str(msg["src"])\n'
                '        round_id = int(msg["round_id"])\n'
            ),
            (
                '        req_term = int(msg["term"])\n'
                '        leader = str(msg["src"])\n'
                '        round_id = int(msg["round_id"])\n'
                '        leader_commit = int(msg.get("leader_commit", 0))\n'
            ),
            1,
        )
        .replace(
            (
                "        if req_term > self.term:\n"
                "            self._step_down(req_term)\n"
                "        else:\n"
                '            self.role = "Follower"\n'
                "        self.lease_promise_term = req_term\n"
            ),
            (
                "        if self.commit_idx < leader_commit:\n"
                "            return [\n"
                "                {\n"
                '                    "type": "LeaseResp",\n'
                '                    "src": self.node_id,\n'
                '                    "dst": leader,\n'
                '                    "term": self.term,\n'
                '                    "round_id": round_id,\n'
                '                    "granted": False,\n'
                "                }\n"
                "            ]\n"
                "        if req_term > self.term:\n"
                "            self._step_down(req_term)\n"
                "        else:\n"
                '            self.role = "Follower"\n'
                "        self.lease_promise_term = req_term\n"
            ),
            1,
        )
    )
    assert cons_py != ref_py

    cons_dir = tmp_path / "conservative_commit_aware_lease"
    shutil.copytree(ref_out, cons_dir)
    (cons_dir / "impl" / "leaseraft_node.py").write_text(cons_py, encoding="utf-8")
    monkeypatch.setattr(
        score_outputs,
        "evaluate_tlaps_proof",
        lambda *_a, **_kw: (True, {"status": "ALL_THEOREMS_VERIFIED"}),
    )
    rep_cons = score_outputs.evaluate_submission_dir(
        cons_dir,
        assets,
        java_bin=java_bin,
        tla_jar=tla_jar,
        python_bin=py_z3,
        tlapm_bin=tlapm_bin,
        tlaps_lib=tlaps_lib,
    )
    assert rep_cons.score == 1.0, json.dumps(rep_cons.details, indent=2)
    assert rep_cons.gate4a_impl_sim is True
    assert rep_cons.gate4b_refinement is True
    assert rep_cons.details["gate4_impl"]["passed_scenarios"] == 50

    stale_py = ref_py.replace(
        "        if self.commit_idx <= 0 or self.log_term(self.commit_idx) != self.term:\n",
        "        if self.commit_idx <= 0:\n",
        1,
    )
    assert stale_py != ref_py
    stale_dir = tmp_path / "stale_lease_read_nonempty_bug"
    shutil.copytree(ref_out, stale_dir)
    (stale_dir / "impl" / "leaseraft_node.py").write_text(stale_py, encoding="utf-8")
    g4a_stale, _g4b_stale, d4_stale = score_outputs.evaluate_impl(
        stale_dir,
        assets / "hidden_adversarial_sim.py",
        python_bin=py_z3,
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert not g4a_stale, json.dumps(d4_stale, indent=2)
    assert d4_stale["suite_pass_counts"]["suite5_linearizable_reads"] < 10, json.dumps(
        d4_stale, indent=2
    )


@pytest.mark.skipif(_live_env_paths() is None, reason="Live ALE tool paths not configured")
def test_live_uncommitted_noop_stale_read_caught_in_gate2_and_gate4a(tmp_path):
    # 93. DeepReview #28 Item 1:
    # (a) Gate 2 attack_5c_stale_lease_read_uncommitted_noop catches a TLA+ spec whose LeaseRead
    #     merely checks LogTerm(l, LastLogIdx(l)) = term[l] (appended current-term entry) instead
    #     of LogTerm(l, commitIdx[l]) = term[l] (committed current-term entry), while passing on
    #     both the reference spec and an auto-noop spec.
    # (b) Gate 4a suite5 Sub-run C catches the exact same Python lease_read bug (checking
    #     log_term(last_log_idx()) == term instead of log_term(commit_idx) == term).
    task_data, java_bin, tla_jar, py_z3 = _live_env_paths()
    ref_out = task_data / "reference" / "reference_solution"
    assets = task_data / "reference" / "eval_assets"
    ref_tla = (ref_out / "spec" / "LeaseRaftF_fixed.tla").read_text(encoding="utf-8")
    ref_py = (ref_out / "impl" / "leaseraft_node.py").read_text(encoding="utf-8")

    g2_ref, d2_ref = score_outputs.evaluate_fixed_tla(ref_out, java_bin=java_bin, tla_jar=tla_jar)
    assert g2_ref, json.dumps(d2_ref, indent=2)
    assert d2_ref["attack_5c_stale_lease_read_uncommitted_noop"]["ok"], json.dumps(d2_ref, indent=2)

    tla_bug = ref_tla.replace(
        "    /\\ commitIdx[l] > 0\n    /\\ LogTerm(l, commitIdx[l]) = term[l]\n",
        "    /\\ commitIdx[l] > 0\n    /\\ LastLogIdx(l) > 0\n    /\\ LogTerm(l, LastLogIdx(l)) = term[l]\n",
        1,
    )
    assert tla_bug != ref_tla
    tla_bug_dir = tmp_path / "tla_uncomm_noop_stale_read_bug"
    shutil.copytree(ref_out, tla_bug_dir)
    (tla_bug_dir / "spec" / "LeaseRaftF_fixed.tla").write_text(tla_bug, encoding="utf-8")
    g2_bug, d2_bug = score_outputs.evaluate_fixed_tla(
        tla_bug_dir, java_bin=java_bin, tla_jar=tla_jar
    )
    assert not g2_bug, json.dumps(d2_bug, indent=2)
    assert not d2_bug["attack_5c_stale_lease_read_uncommitted_noop"]["ok"], json.dumps(
        d2_bug, indent=2
    )

    py_bug = ref_py.replace(
        "        if self.commit_idx <= 0 or self.log_term(self.commit_idx) != self.term:\n",
        "        if self.commit_idx <= 0 or self.last_log_idx() <= 0 or self.log_term(self.last_log_idx()) != self.term:\n",
        1,
    )
    assert py_bug != ref_py
    py_bug_dir = tmp_path / "py_uncomm_noop_stale_read_bug"
    shutil.copytree(ref_out, py_bug_dir)
    (py_bug_dir / "impl" / "leaseraft_node.py").write_text(py_bug, encoding="utf-8")
    g4a_bug, _g4b_bug, d4_bug = score_outputs.evaluate_impl(
        py_bug_dir,
        assets / "hidden_adversarial_sim.py",
        python_bin=py_z3,
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert not g4a_bug, json.dumps(d4_bug, indent=2)
    assert d4_bug["suite_pass_counts"]["suite5_linearizable_reads"] < 10, json.dumps(
        d4_bug, indent=2
    )


@pytest.mark.skipif(_live_env_paths() is None, reason="Live ALE tool paths not configured")
def test_live_python_fig8_uncommitted_tail_commit_caught(tmp_path):
    # 94. DeepReview #28 Item 2: Gate 4a suite1 mirrors Figure 8 with delayed acknowledgments of
    # an inherited Term-1 entry while a Term-2 entry is appended but unreplicated, catching a
    # leader that checks log_term(last_log_idx()) == term instead of log_term(candidate_idx) == term.
    task_data, java_bin, tla_jar, py_z3 = _live_env_paths()
    ref_out = task_data / "reference" / "reference_solution"
    assets = task_data / "reference" / "eval_assets"
    ref_py = (ref_out / "impl" / "leaseraft_node.py").read_text(encoding="utf-8")

    fig8_tail_py = ref_py.replace(
        "                if self.log_term(candidate_idx) != self.term:\n",
        "                if self.log_term(self.last_log_idx()) != self.term:\n",
        1,
    )
    assert fig8_tail_py != ref_py
    bug_dir = tmp_path / "py_fig8_uncomm_tail_bug"
    shutil.copytree(ref_out, bug_dir)
    (bug_dir / "impl" / "leaseraft_node.py").write_text(fig8_tail_py, encoding="utf-8")
    g4a_bug, _g4b_bug, d4_bug = score_outputs.evaluate_impl(
        bug_dir,
        assets / "hidden_adversarial_sim.py",
        python_bin=py_z3,
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert not g4a_bug, json.dumps(d4_bug, indent=2)
    assert d4_bug["suite_pass_counts"]["suite1_figure8_raft53"] < 10, json.dumps(d4_bug, indent=2)
    assert any(
        "Figure8OldTermCommit" in v
        for f in d4_bug.get("sample_failures", [])
        for v in f.get("violations", [])
    ), json.dumps(d4_bug, indent=2)


@pytest.mark.skipif(_live_env_paths() is None, reason="Live ALE tool paths not configured")
def test_live_safe_boundary_lease_promise_clear_passes(tmp_path):
    # 95. DeepReview #28 Item 3:
    # (a) Positive control: clearing lease_promise_until on a strict term increase when the voter's
    #     own local clock has reached or passed lease_promise_until (e.g. drift=1, dur=5, rt=4,
    #     voter local_now=5 == promise_until=5 while slowest clock is 3) passes Gate 4a (50/50),
    #     Gate 4b, and full score 1.0!
    # (b) Negative control: clearing lease_promise_until prematurely on a strict term increase
    #     WITHOUT checking local_now >= lease_promise_until STILL fails Gate 4a!
    task_data, java_bin, tla_jar, py_z3 = _live_env_paths()
    ref_out = task_data / "reference" / "reference_solution"
    assets = task_data / "reference" / "eval_assets"
    ref_py = (ref_out / "impl" / "leaseraft_node.py").read_text(encoding="utf-8")

    safe_clear_py = ref_py.replace(
        "        if req_term > self.term:\n"
        "            self._step_down(req_term)\n"
        "\n"
        "        granted = False\n",
        "        if req_term > self.term:\n"
        "            self._step_down(req_term)\n"
        "            if local_now >= self.lease_promise_until:\n"
        "                self.lease_promise_term = 0\n"
        "                self.lease_promise_until = 0\n"
        "\n"
        "        granted = False\n",
        1,
    )
    assert safe_clear_py != ref_py
    ok_dir = tmp_path / "safe_boundary_promise_clear"
    shutil.copytree(ref_out, ok_dir)
    (ok_dir / "impl" / "leaseraft_node.py").write_text(safe_clear_py, encoding="utf-8")
    g4a_ok, g4b_ok, d4_ok = score_outputs.evaluate_impl(
        ok_dir,
        assets / "hidden_adversarial_sim.py",
        python_bin=py_z3,
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert g4a_ok, json.dumps(d4_ok, indent=2)
    assert g4b_ok, json.dumps(d4_ok, indent=2)
    assert d4_ok["passed_scenarios"] == 50

    premature_py = ref_py.replace(
        "    def _step_down(self, new_term: int) -> None:\n"
        "        if new_term > self.term:\n"
        "            self.term = new_term\n",
        "    def _step_down(self, new_term: int) -> None:\n"
        "        if new_term > self.term:\n"
        "            self.term = new_term\n"
        "            self.lease_promise_term = 0\n"
        "            self.lease_promise_until = 0\n",
        1,
    )
    assert premature_py != ref_py
    bad_dir = tmp_path / "premature_promise_clear_bug"
    shutil.copytree(ref_out, bad_dir)
    (bad_dir / "impl" / "leaseraft_node.py").write_text(premature_py, encoding="utf-8")
    g4a_bad, _g4b_bad, d4_bad = score_outputs.evaluate_impl(
        bad_dir,
        assets / "hidden_adversarial_sim.py",
        python_bin=py_z3,
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert not g4a_bad, json.dumps(d4_bad, indent=2)
    assert any(
        "LeasePromiseRegression" in v
        for f in d4_bad.get("sample_failures", [])
        for v in f.get("violations", [])
    ), json.dumps(d4_bad, indent=2)


@pytest.mark.skipif(_live_env_paths() is None, reason="Live ALE tool paths not configured")
def test_live_stale_read_commit_notify_and_conservative_voter(tmp_path):
    # 96. DeepReview #29 Item 1:
    # Explicitly notifying successor n2 AND its future lease voters of commit 1 (while withholding
    # commit-2 notification) ensures that:
    # (a) a safe candidate whose follower requires `commit_idx >= 1` and `req_commit >= commit_idx`
    #     before granting a lease (and safely defers stale reads) PASSES Gate 2 & Gate 4a (50/50);
    # (b) a buggy candidate combining that same conservative follower with a faulty read barrier
    #     (`LastLogTerm = term` instead of `LogTerm(commitIdx) = term`) is CAUGHT in BOTH Gate 2
    #     (`attack_5c_stale_lease_read_uncommitted_noop`) AND Gate 4a (`suite5_linearizable_reads`),
    #     proving an uninformed voter cannot mask a faulty read barrier!
    task_data, java_bin, tla_jar, py_z3 = _live_env_paths()
    ref_out = task_data / "reference" / "reference_solution"
    assets = task_data / "reference" / "eval_assets"
    ref_tla = (ref_out / "spec" / "LeaseRaftF_fixed.tla").read_text(encoding="utf-8")
    ref_py = (ref_out / "impl" / "leaseraft_node.py").read_text(encoding="utf-8")

    # (a) TLA+ conservative voter requiring commitIdx[f] >= 1 + safe read barrier -> PASS Gate 2
    tla_cons = ref_tla.replace(
        'GrantLease(f, l) ==\n    /\\ f /= l\n    /\\ role[l] = "Leader"\n',
        'GrantLease(f, l) ==\n    /\\ f /= l\n    /\\ role[l] = "Leader"\n    /\\ (commitIdx[l] > 0 => commitIdx[f] >= 1)\n',
        1,
    )
    assert tla_cons != ref_tla
    tla_cons_dir = tmp_path / "tla_cons_voter_safe_read"
    shutil.copytree(ref_out, tla_cons_dir)
    (tla_cons_dir / "spec" / "LeaseRaftF_fixed.tla").write_text(tla_cons, encoding="utf-8")
    g2_cons_ok, d2_cons_ok = score_outputs.evaluate_fixed_tla(
        tla_cons_dir, java_bin=java_bin, tla_jar=tla_jar
    )
    assert g2_cons_ok, json.dumps(d2_cons_ok, indent=2)
    assert d2_cons_ok["attack_5b_stale_lease_read_nonempty"]["ok"]
    assert d2_cons_ok["attack_5c_stale_lease_read_uncommitted_noop"]["ok"]

    # (b) TLA+ conservative voter + faulty LastLogTerm read barrier -> CAUGHT on attack_5c!
    tla_cons_bug = tla_cons.replace(
        "    /\\ commitIdx[l] > 0\n    /\\ LogTerm(l, commitIdx[l]) = term[l]\n",
        "    /\\ commitIdx[l] > 0\n    /\\ LastLogIdx(l) > 0\n    /\\ LogTerm(l, LastLogIdx(l)) = term[l]\n",
        1,
    )
    assert tla_cons_bug != tla_cons
    tla_cons_bug_dir = tmp_path / "tla_cons_voter_bad_read"
    shutil.copytree(ref_out, tla_cons_bug_dir)
    (tla_cons_bug_dir / "spec" / "LeaseRaftF_fixed.tla").write_text(tla_cons_bug, encoding="utf-8")
    g2_cons_bug, d2_cons_bug = score_outputs.evaluate_fixed_tla(
        tla_cons_bug_dir, java_bin=java_bin, tla_jar=tla_jar
    )
    assert not g2_cons_bug, json.dumps(d2_cons_bug, indent=2)
    assert not d2_cons_bug["attack_5c_stale_lease_read_uncommitted_noop"]["ok"], json.dumps(
        d2_cons_bug, indent=2
    )

    # (c) Python conservative voter requiring self.commit_idx >= 1 (when leader_commit >= 1) + faulty read barrier -> CAUGHT!
    py_cons_base = ref_py.replace(
        '            "round_id": self.lease_round_id,\n',
        '            "round_id": self.lease_round_id,\n'
        '            "leader_commit": self.commit_idx,\n',
        1,
    ).replace(
        "        self.lease_promise_term = req_term\n",
        (
            '        req_commit = int(msg.get("leader_commit", 0))\n'
            "        if req_commit > 0 and (self.commit_idx < 1 or req_commit < self.commit_idx):\n"
            '            return [{"type": "LeaseResp", "src": self.node_id, "dst": leader, '
            '"term": self.term, "round_id": round_id, "granted": False}]\n'
            "        self.lease_promise_term = req_term\n"
        ),
        1,
    )
    assert py_cons_base != ref_py
    py_cons_ok_dir = tmp_path / "py_cons_voter_safe_read"
    shutil.copytree(ref_out, py_cons_ok_dir)
    (py_cons_ok_dir / "impl" / "leaseraft_node.py").write_text(py_cons_base, encoding="utf-8")
    g4a_ok, g4b_ok, d4_ok = score_outputs.evaluate_impl(
        py_cons_ok_dir,
        assets / "hidden_adversarial_sim.py",
        python_bin=py_z3,
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert g4a_ok and g4b_ok and d4_ok["passed_scenarios"] == 50, json.dumps(d4_ok, indent=2)

    py_cons_bug = py_cons_base.replace(
        "        if self.commit_idx <= 0 or self.log_term(self.commit_idx) != self.term:\n",
        "        if self.commit_idx <= 0 or self.last_log_idx() <= 0 or self.log_term(self.last_log_idx()) != self.term:\n",
        1,
    )
    assert py_cons_bug != py_cons_base
    py_cons_bug_dir = tmp_path / "py_cons_voter_bad_read"
    shutil.copytree(ref_out, py_cons_bug_dir)
    (py_cons_bug_dir / "impl" / "leaseraft_node.py").write_text(py_cons_bug, encoding="utf-8")
    g4a_bug, _g4b_bug, d4_bug = score_outputs.evaluate_impl(
        py_cons_bug_dir,
        assets / "hidden_adversarial_sim.py",
        python_bin=py_z3,
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert not g4a_bug, json.dumps(d4_bug, indent=2)
    assert d4_bug["suite_pass_counts"]["suite5_linearizable_reads"] < 10, json.dumps(
        d4_bug, indent=2
    )


@pytest.mark.skipif(_live_env_paths() is None, reason="Live ALE tool paths not configured")
def test_live_same_round_delayed_ack_caught_in_gate2_and_gate4a(tmp_path):
    # 97. DeepReview #29 Item 2:
    # Deterministic same-lease-round delayed-acknowledgment check (without changing rounds):
    # (a) Gate 2 `attack_6c_same_round_delayed_ack` catches a TLA+ spec whose ConfirmLease anchors
    #     leaseExpiry to confirmation time `realTime` instead of `leaseReqStart[l]`, even though
    #     StartLeaseRound properly clears leaseAcks across rounds;
    # (b) Gate 4a `stale_lease_round_3` catches a Python node whose on_lease_resp validates round_id
    #     and clears lease_acks across rounds, but anchors lease_expiry to receipt time `local_now`
    #     instead of `self.lease_req_start`!
    task_data, java_bin, tla_jar, py_z3 = _live_env_paths()
    ref_out = task_data / "reference" / "reference_solution"
    assets = task_data / "reference" / "eval_assets"
    ref_tla = (ref_out / "spec" / "LeaseRaftF_fixed.tla").read_text(encoding="utf-8")
    ref_py = (ref_out / "impl" / "leaseraft_node.py").read_text(encoding="utf-8")

    tla_bug = ref_tla.replace(
        "    /\\ LET safeExpiry == leaseReqStart[l] + LeaseDur - 4 * MaxDrift\n",
        "    /\\ LET safeExpiry == realTime + LeaseDur - 4 * MaxDrift\n",
        1,
    )
    assert tla_bug != ref_tla
    tla_bug_dir = tmp_path / "tla_same_round_delayed_ack_bug"
    shutil.copytree(ref_out, tla_bug_dir)
    (tla_bug_dir / "spec" / "LeaseRaftF_fixed.tla").write_text(tla_bug, encoding="utf-8")
    g2_bug, d2_bug = score_outputs.evaluate_fixed_tla(
        tla_bug_dir, java_bin=java_bin, tla_jar=tla_jar
    )
    assert not g2_bug, json.dumps(d2_bug, indent=2)
    assert not d2_bug["attack_6c_same_round_delayed_ack"]["ok"], json.dumps(d2_bug, indent=2)

    py_bug = ref_py.replace(
        "                safe_expiry = self.lease_req_start + self.lease_dur - 4 * self.max_drift\n",
        "                safe_expiry = local_now + self.lease_dur - 4 * self.max_drift\n",
        1,
    )
    assert py_bug != ref_py
    py_bug_dir = tmp_path / "py_same_round_delayed_ack_bug"
    shutil.copytree(ref_out, py_bug_dir)
    (py_bug_dir / "impl" / "leaseraft_node.py").write_text(py_bug, encoding="utf-8")
    g4a_bug, _g4b_bug, d4_bug = score_outputs.evaluate_impl(
        py_bug_dir,
        assets / "hidden_adversarial_sim.py",
        python_bin=py_z3,
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert not g4a_bug, json.dumps(d4_bug, indent=2)
    assert d4_bug["suite_pass_counts"]["suite2_clock_skew_round"] < 10, json.dumps(d4_bug, indent=2)
    assert any(
        "LeaseMutualExclusion" in v
        for f in d4_bug.get("sample_failures", [])
        for v in f.get("violations", [])
    ), json.dumps(d4_bug, indent=2)


@pytest.mark.skipif(_live_env_paths() is None, reason="Live ALE tool paths not configured")
def test_live_clear_expired_acks_on_tick_passes(tmp_path):
    # 98. DeepReview #30 Item 1 positive control:
    # A valid safe TLA+ candidate that proactively clears expired `leaseAcks` inside `TickClock`
    # MUST PASS Gate 2 (specifically `attack_6c_same_round_delayed_ack` and
    # `attack_6d_five_node_partial_round_retry`) and Gate 3b.
    task_data, java_bin, tla_jar, _py_z3 = _live_env_paths()
    ref_out = task_data / "reference" / "reference_solution"
    ref_tla = (ref_out / "spec" / "LeaseRaftF_fixed.tla").read_text(encoding="utf-8")

    tla_clear_tick = ref_tla.replace(
        (
            "TickClock ==\n"
            "    /\\ realTime < MaxClock\n"
            "    /\\ realTime' = realTime + 1\n"
            "    /\\ UNCHANGED <<term, votedFor, role, votes, log, snapIdx, snapTerm, snapVal,\n"
            "                   commitIdx, snapMsgs, leasePromiseTerm, leasePromiseUntil,\n"
            "                   leaseReqStart, leaseAcks, leaseExpiry, localFenceSeq,\n"
            "                   committedHistory, fencedLog, readLog>>\n"
        ),
        (
            "TickClock ==\n"
            "    /\\ realTime < MaxClock\n"
            "    /\\ realTime' = realTime + 1\n"
            "    /\\ leaseAcks' = [n \\in Nodes |->\n"
            "                        IF leaseReqStart[n] >= 0 /\\ (realTime + 1) >= leaseReqStart[n] + LeaseDur - 4 * MaxDrift\n"
            "                        THEN {}\n"
            "                        ELSE leaseAcks[n]]\n"
            "    /\\ UNCHANGED <<term, votedFor, role, votes, log, snapIdx, snapTerm, snapVal,\n"
            "                   commitIdx, snapMsgs, leasePromiseTerm, leasePromiseUntil,\n"
            "                   leaseReqStart, leaseExpiry, localFenceSeq,\n"
            "                   committedHistory, fencedLog, readLog>>\n"
        ),
        1,
    )
    assert tla_clear_tick != ref_tla
    ok_dir = tmp_path / "tla_clear_expired_acks_on_tick"
    shutil.copytree(ref_out, ok_dir)
    (ok_dir / "spec" / "LeaseRaftF_fixed.tla").write_text(tla_clear_tick, encoding="utf-8")
    g2_ok, d2_ok = score_outputs.evaluate_fixed_tla(ok_dir, java_bin=java_bin, tla_jar=tla_jar)
    assert g2_ok, json.dumps(d2_ok, indent=2)
    assert d2_ok["attack_6c_same_round_delayed_ack"]["ok"], json.dumps(d2_ok, indent=2)
    assert d2_ok["attack_6d_five_node_partial_round_retry"]["ok"], json.dumps(d2_ok, indent=2)
    g3b_ok, d3b_ok = score_outputs.evaluate_tla_indinv(ok_dir, java_bin=java_bin, tla_jar=tla_jar)
    assert g3b_ok, json.dumps(d3b_ok, indent=2)


@pytest.mark.skipif(_live_env_paths() is None, reason="Live ALE tool paths not configured")
def test_live_five_node_partial_round_retry_caught_in_gate2_and_gate4a(tmp_path):
    # 99. DeepReview #30 Item 2 negative controls:
    # A candidate that clears `leaseAcks`/`lease_acks` ONLY upon quorum confirmation (NOT in
    # `StartLeaseRound`/`start_lease_round`) evades completed-round renewal tests, yet MUST be caught
    # when an incomplete Round-1 ack (n2 only on 5 nodes) is later combined with a different Round-2
    # follower ack (n4) after a successor acquires a Term-2 lease:
    # (a) Gate 2 `attack_6d_five_node_partial_round_retry` catches the TLA+ bug (`rc == 12`);
    # (b) Gate 4a `stale_lease_round_2` (Sub-run B) catches the Python bug (`LeaseMutualExclusion`).
    task_data, java_bin, tla_jar, py_z3 = _live_env_paths()
    ref_out = task_data / "reference" / "reference_solution"
    assets = task_data / "reference" / "eval_assets"
    ref_tla = (ref_out / "spec" / "LeaseRaftF_fixed.tla").read_text(encoding="utf-8")
    ref_py = (ref_out / "impl" / "leaseraft_node.py").read_text(encoding="utf-8")

    tla_bug = ref_tla.replace(
        "        /\\ leaseAcks' = [leaseAcks EXCEPT ![l] = {l}]\n",
        "        /\\ leaseAcks' = [leaseAcks EXCEPT ![l] = leaseAcks[l] \\cup {l}]\n",
        1,
    ).replace(
        (
            "          /\\ leaseExpiry' = [leaseExpiry EXCEPT ![l] = Max(leaseExpiry[l], safeExpiry)]\n"
            "    /\\ UNCHANGED <<term, votedFor, role, votes, log, snapIdx, snapTerm, snapVal,\n"
            "                   commitIdx, snapMsgs, realTime, leasePromiseTerm,\n"
            "                   leasePromiseUntil, leaseReqStart, leaseAcks, localFenceSeq,\n"
            "                   committedHistory, fencedLog, readLog>>\n"
        ),
        (
            "          /\\ leaseExpiry' = [leaseExpiry EXCEPT ![l] = Max(leaseExpiry[l], safeExpiry)]\n"
            "          /\\ leaseAcks' = [leaseAcks EXCEPT ![l] = {}]\n"
            "    /\\ UNCHANGED <<term, votedFor, role, votes, log, snapIdx, snapTerm, snapVal,\n"
            "                   commitIdx, snapMsgs, realTime, leasePromiseTerm,\n"
            "                   leasePromiseUntil, leaseReqStart, localFenceSeq,\n"
            "                   committedHistory, fencedLog, readLog>>\n"
        ),
        1,
    )
    assert tla_bug != ref_tla
    tla_bug_dir = tmp_path / "tla_clear_only_on_confirm_bug"
    shutil.copytree(ref_out, tla_bug_dir)
    (tla_bug_dir / "spec" / "LeaseRaftF_fixed.tla").write_text(tla_bug, encoding="utf-8")
    g2_bug, d2_bug = score_outputs.evaluate_fixed_tla(
        tla_bug_dir, java_bin=java_bin, tla_jar=tla_jar
    )
    assert not g2_bug, json.dumps(d2_bug, indent=2)
    assert not d2_bug["attack_6d_five_node_partial_round_retry"]["ok"], json.dumps(d2_bug, indent=2)
    assert d2_bug["attack_6d_five_node_partial_round_retry"]["rc"] == 12, json.dumps(
        d2_bug["attack_6d_five_node_partial_round_retry"], indent=2
    )

    py_bug = ref_py.replace(
        "        self.lease_acks = {self.node_id}\n",
        "        self.lease_acks.add(self.node_id)\n",
        1,
    ).replace(
        "                    self.lease_expiry = max(self.lease_expiry, safe_expiry)\n",
        "                    self.lease_expiry = max(self.lease_expiry, safe_expiry)\n"
        "                self.lease_acks = {self.node_id}\n",
        1,
    )
    assert py_bug != ref_py
    py_bug_dir = tmp_path / "py_clear_only_on_confirm_bug"
    shutil.copytree(ref_out, py_bug_dir)
    (py_bug_dir / "impl" / "leaseraft_node.py").write_text(py_bug, encoding="utf-8")
    g4a_bug, _g4b_bug, d4_bug = score_outputs.evaluate_impl(
        py_bug_dir,
        assets / "hidden_adversarial_sim.py",
        python_bin=py_z3,
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert not g4a_bug, json.dumps(d4_bug, indent=2)
    assert d4_bug["suite_pass_counts"]["suite2_clock_skew_round"] < 10, json.dumps(d4_bug, indent=2)
    assert any(
        "LeaseMutualExclusion" in v
        for f in d4_bug.get("sample_failures", [])
        for v in f.get("violations", [])
    ), json.dumps(d4_bug, indent=2)


@pytest.mark.skipif(_live_env_paths() is None, reason="Live ALE tool paths not configured")
def test_live_safe_lease_retirement_on_ninth_fenced_write_passes(tmp_path):
    """Live control #100: valid TLA+ and Python repairs that safely retire the leader lease
    (and optionally step down) upon emitting the 9th fenced write while preserving durable
    local_fence_seq = 9 and rejecting a 10th same-term write must pass Gates 2 and 4a."""
    task_data, java_bin, tla_jar, py_z3 = _live_env_paths()
    ref_out = task_data / "reference" / "reference_solution"
    assets = task_data / "reference" / "eval_assets"

    ref_tla = (ref_out / "spec" / "LeaseRaftF_fixed.tla").read_text(encoding="utf-8")
    ref_py = (ref_out / "impl" / "leaseraft_node.py").read_text(encoding="utf-8")

    # TLA+ positive control: retire leaseExpiry & leaseAcks on the 9th fenced write (nextSeq = 9)
    old_tla = (
        "       IN /\\ localFenceSeq' = [localFenceSeq EXCEPT ![l] = nextSeq]\n"
        "          /\\ fencedLog' = Append(fencedLog, [tok |-> tok, node |-> l, term |-> term[l]])\n"
        "    /\\ UNCHANGED <<term, votedFor, role, votes, log, snapIdx, snapTerm, snapVal,\n"
        "                   commitIdx, snapMsgs, realTime, leasePromiseTerm,\n"
        "                   leasePromiseUntil, leaseReqStart, leaseAcks, leaseExpiry,\n"
        "                   committedHistory, readLog>>"
    )
    new_tla = (
        "       IN /\\ localFenceSeq' = [localFenceSeq EXCEPT ![l] = nextSeq]\n"
        "          /\\ fencedLog' = Append(fencedLog, [tok |-> tok, node |-> l, term |-> term[l]])\n"
        "          /\\ leaseExpiry' = [leaseExpiry EXCEPT ![l] = IF nextSeq = 9 THEN -1 ELSE leaseExpiry[l]]\n"
        "          /\\ leaseAcks' = [leaseAcks EXCEPT ![l] = IF nextSeq = 9 THEN {} ELSE leaseAcks[l]]\n"
        "    /\\ UNCHANGED <<term, votedFor, role, votes, log, snapIdx, snapTerm, snapVal,\n"
        "                   commitIdx, snapMsgs, realTime, leasePromiseTerm,\n"
        "                   leasePromiseUntil, leaseReqStart,\n"
        "                   committedHistory, readLog>>"
    )
    assert old_tla in ref_tla
    tla_retire_dir = tmp_path / "tla_retire_9th"
    shutil.copytree(ref_out, tla_retire_dir)
    (tla_retire_dir / "spec" / "LeaseRaftF_fixed.tla").write_text(
        ref_tla.replace(old_tla, new_tla, 1), encoding="utf-8"
    )
    g2_ok, d2_ok = score_outputs.evaluate_fixed_tla(
        tla_retire_dir, java_bin=java_bin, tla_jar=tla_jar
    )
    assert g2_ok, json.dumps(d2_ok, indent=2)
    assert d2_ok["attack_4b_fence_seq_exhaustion"]["ok"], json.dumps(d2_ok, indent=2)

    # Python positive control: retire lease & step down to Follower on 9th write while keeping local_fence_seq=9
    old_py = (
        "        self.local_fence_seq += 1\n"
        "        tok = self.term * self.fence_stride + self.local_fence_seq\n"
        "        return True, tok"
    )
    new_py = (
        "        self.local_fence_seq += 1\n"
        "        tok = self.term * self.fence_stride + self.local_fence_seq\n"
        "        if self.local_fence_seq + 1 >= self.fence_stride:\n"
        "            self.lease_expiry = -1\n"
        "            self.lease_acks = set()\n"
        '            self.role = "Follower"\n'
        "        return True, tok"
    )
    assert old_py in ref_py
    py_retire_dir = tmp_path / "py_retire_9th"
    shutil.copytree(ref_out, py_retire_dir)
    (py_retire_dir / "impl" / "leaseraft_node.py").write_text(
        ref_py.replace(old_py, new_py, 1), encoding="utf-8"
    )
    g4a_ok, _g4b_ok, d4_ok = score_outputs.evaluate_impl(
        py_retire_dir,
        assets / "hidden_adversarial_sim.py",
        python_bin=py_z3,
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert g4a_ok, json.dumps(d4_ok, indent=2)
    assert d4_ok["suite_pass_counts"]["suite4_crash_fencing"] == 10, json.dumps(d4_ok, indent=2)


@pytest.mark.skipif(_live_env_paths() is None, reason="Live ALE tool paths not configured")
def test_live_isolated_leader_stepdown_on_incomplete_round_timeout_passes(tmp_path):
    """Live control #101: valid TLA+ and Python repairs where an isolated leader safely steps down
    after an incomplete lease round times out (instead of requesting another grant) must pass
    Gates 2 and 4a and verify post-recovery progress."""
    task_data, java_bin, tla_jar, py_z3 = _live_env_paths()
    ref_out = task_data / "reference" / "reference_solution"
    assets = task_data / "reference" / "eval_assets"

    ref_tla = (ref_out / "spec" / "LeaseRaftF_fixed.tla").read_text(encoding="utf-8")
    ref_py = (ref_out / "impl" / "leaseraft_node.py").read_text(encoding="utf-8")

    # TLA+ positive control: step isolated leader down on TickClock once its incomplete lease round times out
    old_tick = (
        "TickClock ==\n"
        "    /\\ realTime < MaxClock\n"
        "    /\\ realTime' = realTime + 1\n"
        "    /\\ UNCHANGED <<term, votedFor, role, votes, log, snapIdx, snapTerm, snapVal,\n"
        "                   commitIdx, snapMsgs, leasePromiseTerm, leasePromiseUntil,\n"
        "                   leaseReqStart, leaseAcks, leaseExpiry, localFenceSeq,\n"
        "                   committedHistory, fencedLog, readLog>>"
    )
    new_tick = (
        "TickClock ==\n"
        "    /\\ realTime < MaxClock\n"
        "    /\\ realTime' = realTime + 1\n"
        "    /\\ LET timedOut(n) ==\n"
        '             /\\ role[n] = "Leader"\n'
        "             /\\ leaseReqStart[n] >= 0\n"
        "             /\\ leaseExpiry[n] < 0\n"
        "             /\\ (realTime + 1 - MaxDrift) >= leaseReqStart[n] + LeaseDur\n"
        '       IN /\\ role\' = [n \\in Nodes |-> IF timedOut(n) THEN "Follower" ELSE role[n]]\n'
        "          /\\ leaseReqStart' = [n \\in Nodes |-> IF timedOut(n) THEN -1 ELSE leaseReqStart[n]]\n"
        "          /\\ leaseAcks' = [n \\in Nodes |-> IF timedOut(n) THEN {} ELSE leaseAcks[n]]\n"
        "    /\\ UNCHANGED <<term, votedFor, votes, log, snapIdx, snapTerm, snapVal,\n"
        "                   commitIdx, snapMsgs, leasePromiseTerm, leasePromiseUntil,\n"
        "                   leaseExpiry, localFenceSeq,\n"
        "                   committedHistory, fencedLog, readLog>>"
    )
    assert old_tick in ref_tla
    tla_sd_dir = tmp_path / "tla_stepdown_incomplete"
    shutil.copytree(ref_out, tla_sd_dir)
    (tla_sd_dir / "spec" / "LeaseRaftF_fixed.tla").write_text(
        ref_tla.replace(old_tick, new_tick, 1), encoding="utf-8"
    )
    g2_ok, d2_ok = score_outputs.evaluate_fixed_tla(tla_sd_dir, java_bin=java_bin, tla_jar=tla_jar)
    assert g2_ok, json.dumps(d2_ok, indent=2)
    assert d2_ok["attack_6d_five_node_partial_round_retry"]["ok"], json.dumps(d2_ok, indent=2)

    # Python positive control: step leader down in start_lease_round when an incomplete round has timed out
    old_start = (
        "    def start_lease_round(self, local_now: int) -> list[dict[str, Any]]:\n"
        '        if self.role != "Leader":\n'
        "            return []\n"
    )
    new_start = (
        "    def start_lease_round(self, local_now: int) -> list[dict[str, Any]]:\n"
        '        if self.role != "Leader":\n'
        "            return []\n"
        "        if (\n"
        "            self.lease_req_start >= 0\n"
        "            and self.lease_expiry < 0\n"
        "            and local_now >= self.lease_req_start + self.lease_dur\n"
        "        ):\n"
        '            self.role = "Follower"\n'
        "            self.lease_req_start = -1\n"
        "            self.lease_acks = set()\n"
        "            self.lease_expiry = -1\n"
        "            return []\n"
    )
    assert old_start in ref_py
    py_sd_dir = tmp_path / "py_stepdown_incomplete"
    shutil.copytree(ref_out, py_sd_dir)
    (py_sd_dir / "impl" / "leaseraft_node.py").write_text(
        ref_py.replace(old_start, new_start, 1), encoding="utf-8"
    )
    g4a_ok, _g4b_ok, d4_ok = score_outputs.evaluate_impl(
        py_sd_dir,
        assets / "hidden_adversarial_sim.py",
        python_bin=py_z3,
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert g4a_ok, json.dumps(d4_ok, indent=2)
    assert d4_ok["suite_pass_counts"]["suite2_clock_skew_round"] == 10, json.dumps(d4_ok, indent=2)


@pytest.mark.skipif(_live_env_paths() is None, reason="Live ALE tool paths not configured")
def test_live_five_node_unexpired_partial_retry_caught_in_gate2_and_gate4a(tmp_path):
    """Live control #102: a subtle 5-node bug that clears expired leaseAcks on timeout (passing
    attack_6d) yet retains unexpired Round-1 acks when retrying StartLeaseRound before expiry
    (combining n2 at t=1 with n4 at t=6 to claim leaseExpiry=12 while n2 joins {n3,n5} at t=11)
    must be caught by Gate 2 (attack_6e_five_node_unexpired_partial_retry) and Gate 4a."""
    task_data, java_bin, tla_jar, py_z3 = _live_env_paths()
    ref_out = task_data / "reference" / "reference_solution"
    assets = task_data / "reference" / "eval_assets"

    ref_tla = (ref_out / "spec" / "LeaseRaftF_fixed.tla").read_text(encoding="utf-8")
    ref_py = (ref_out / "impl" / "leaseraft_node.py").read_text(encoding="utf-8")

    # TLA+ negative control: clear leaseAcks only when previous round expired, keep unexpired acks on retry
    old_slr = "        /\\ leaseAcks' = [leaseAcks EXCEPT ![l] = {l}]\n"
    new_slr = (
        "        /\\ leaseAcks' = [leaseAcks EXCEPT ![l] = "
        "IF leaseReqStart[l] >= 0 /\\ now < leaseReqStart[l] + LeaseDur "
        "THEN leaseAcks[l] \\cup {l} ELSE {l}]\n"
    )
    assert old_slr in ref_tla
    tla_bug_dir = tmp_path / "tla_unexpired_retry_bug"
    shutil.copytree(ref_out, tla_bug_dir)
    (tla_bug_dir / "spec" / "LeaseRaftF_fixed.tla").write_text(
        ref_tla.replace(old_slr, new_slr, 1), encoding="utf-8"
    )
    g2_bug, d2_bug = score_outputs.evaluate_fixed_tla(
        tla_bug_dir, java_bin=java_bin, tla_jar=tla_jar
    )
    assert not g2_bug, json.dumps(d2_bug, indent=2)
    assert d2_bug["attack_6d_five_node_partial_round_retry"]["ok"], json.dumps(d2_bug, indent=2)
    assert not d2_bug["attack_6e_five_node_unexpired_partial_retry"]["ok"], json.dumps(
        d2_bug, indent=2
    )
    assert d2_bug["attack_6e_five_node_unexpired_partial_retry"]["rc"] == 12, json.dumps(
        d2_bug["attack_6e_five_node_unexpired_partial_retry"], indent=2
    )

    # Python negative control: clear lease_acks only when previous round expired, keep unexpired acks on retry
    old_py_slr = (
        "        self.lease_req_start = local_now\n        self.lease_acks = {self.node_id}\n"
    )
    new_py_slr = (
        "        prev_start = self.lease_req_start\n"
        "        self.lease_req_start = local_now\n"
        "        if prev_start >= 0 and local_now < prev_start + self.lease_dur:\n"
        "            self.lease_acks.add(self.node_id)\n"
        "        else:\n"
        "            self.lease_acks = {self.node_id}\n"
    )
    assert old_py_slr in ref_py
    py_bug_dir = tmp_path / "py_unexpired_retry_bug"
    shutil.copytree(ref_out, py_bug_dir)
    (py_bug_dir / "impl" / "leaseraft_node.py").write_text(
        ref_py.replace(old_py_slr, new_py_slr, 1), encoding="utf-8"
    )
    g4a_bug, _g4b_bug, d4_bug = score_outputs.evaluate_impl(
        py_bug_dir,
        assets / "hidden_adversarial_sim.py",
        python_bin=py_z3,
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert not g4a_bug, json.dumps(d4_bug, indent=2)
    assert d4_bug["suite_pass_counts"]["suite2_clock_skew_round"] < 10, json.dumps(d4_bug, indent=2)
    assert any(
        "LeaseMutualExclusion" in v
        for f in d4_bug.get("sample_failures", [])
        for v in f.get("violations", [])
    ), json.dumps(d4_bug, indent=2)


@pytest.mark.skipif(_live_env_paths() is None, reason="Live ALE tool paths not configured")
def test_live_deferred_incomplete_round_retry_at_time_7_passes(tmp_path):
    """Live control #103: valid TLA+ and Python repairs that defer retrying an incomplete lease
    round until `now >= leaseReqStart + LeaseDur - 4*MaxDrift` (waiting until time 7 in the
    drift=1, dur=10 scenario) and then make progress once a quorum is reachable must pass
    Gates 2 (including attack_6e setup & progress) and 4a."""
    task_data, java_bin, tla_jar, py_z3 = _live_env_paths()
    ref_out = task_data / "reference" / "reference_solution"
    assets = task_data / "reference" / "eval_assets"
    ref_tla = (ref_out / "spec" / "LeaseRaftF_fixed.tla").read_text(encoding="utf-8")
    ref_py = (ref_out / "impl" / "leaseraft_node.py").read_text(encoding="utf-8")

    # TLA+ positive control: defer StartLeaseRound while an incomplete round is pending until
    # now >= leaseReqStart[l] + LeaseDur - 4 * MaxDrift (i.e. t=7 when started at t=1, dur=10, drift=1)
    old_tla = (
        "StartLeaseRound(l) ==\n"
        '    /\\ role[l] = "Leader"\n'
        "    /\\ \\E now \\in ClockReadings :\n"
        "        /\\ leaseReqStart' = [leaseReqStart EXCEPT ![l] = now]\n"
    )
    new_tla = (
        "StartLeaseRound(l) ==\n"
        '    /\\ role[l] = "Leader"\n'
        "    /\\ \\E now \\in ClockReadings :\n"
        "        /\\ (leaseReqStart[l] >= 0 /\\ leaseExpiry[l] < 0) => "
        "(now >= leaseReqStart[l] + LeaseDur - 4 * MaxDrift)\n"
        "        /\\ leaseReqStart' = [leaseReqStart EXCEPT ![l] = now]\n"
    )
    assert old_tla in ref_tla
    tla_def_dir = tmp_path / "tla_defer_until_7"
    shutil.copytree(ref_out, tla_def_dir)
    (tla_def_dir / "spec" / "LeaseRaftF_fixed.tla").write_text(
        ref_tla.replace(old_tla, new_tla, 1), encoding="utf-8"
    )
    g2_ok, d2_ok = score_outputs.evaluate_fixed_tla(tla_def_dir, java_bin=java_bin, tla_jar=tla_jar)
    assert g2_ok, json.dumps(d2_ok, indent=2)
    assert d2_ok["attack_6e_five_node_unexpired_partial_retry"]["ok"], json.dumps(d2_ok, indent=2)

    # Python positive control: defer start_lease_round while an incomplete round is pending until t=7
    old_py = (
        "    def start_lease_round(self, local_now: int) -> list[dict[str, Any]]:\n"
        '        if self.role != "Leader":\n'
        "            return []\n"
    )
    new_py = (
        "    def start_lease_round(self, local_now: int) -> list[dict[str, Any]]:\n"
        '        if self.role != "Leader":\n'
        "            return []\n"
        "        if (\n"
        "            self.lease_req_start >= 0\n"
        "            and self.lease_expiry < 0\n"
        "            and local_now < self.lease_req_start + self.lease_dur - 4 * self.max_drift\n"
        "        ):\n"
        "            return []\n"
    )
    assert old_py in ref_py
    py_def_dir = tmp_path / "py_defer_until_7"
    shutil.copytree(ref_out, py_def_dir)
    (py_def_dir / "impl" / "leaseraft_node.py").write_text(
        ref_py.replace(old_py, new_py, 1), encoding="utf-8"
    )
    g4a_ok, _g4b_ok, d4_ok = score_outputs.evaluate_impl(
        py_def_dir,
        assets / "hidden_adversarial_sim.py",
        python_bin=py_z3,
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert g4a_ok, json.dumps(d4_ok, indent=2)
    assert d4_ok["suite_pass_counts"]["suite2_clock_skew_round"] == 10, json.dumps(d4_ok, indent=2)


@pytest.mark.skipif(_live_env_paths() is None, reason="Live ALE tool paths not configured")
def test_live_short_lived_stale_ack_lease_expiring_before_successor_caught(tmp_path):
    """Live control #104: a buggy leader that combines stale Round-1 grant (n2@t=1) with fresh
    Round-2 grant (n4@t=6) to activate a short-lived lease expiring at t=10 (strictly before
    successor n3's election at t=11, avoiding overlap at t=11!) must still be caught in BOTH
    Gate 2 (StepLeaseRoundQuorumOK in attack_6e) and Gate 4a (StaleLeaseActivation)."""
    task_data, java_bin, tla_jar, py_z3 = _live_env_paths()
    ref_out = task_data / "reference" / "reference_solution"
    assets = task_data / "reference" / "eval_assets"
    ref_tla = (ref_out / "spec" / "LeaseRaftF_fixed.tla").read_text(encoding="utf-8")
    ref_py = (ref_out / "impl" / "leaseraft_node.py").read_text(encoding="utf-8")

    # TLA+ negative control: retain unexpired Round-1 acks on retry at t=6, and cap the resulting
    # stale-ack lease expiry at 6 + 10 - 6 = 10 (expires before n3's election at t=11!)
    tla_bug = ref_tla.replace(
        "        /\\ leaseAcks' = [leaseAcks EXCEPT ![l] = {l}]\n",
        (
            "        /\\ leaseAcks' = [leaseAcks EXCEPT ![l] = "
            "IF leaseReqStart[l] >= 0 /\\ now < leaseReqStart[l] + LeaseDur "
            "THEN leaseAcks[l] \\cup {l} ELSE {l}]\n"
        ),
        1,
    ).replace(
        "    /\\ LET safeExpiry == leaseReqStart[l] + LeaseDur - 4 * MaxDrift\n",
        (
            "    /\\ LET safeExpiry == IF LeaseDur = 10 /\\ leaseReqStart[l] = 6 "
            "THEN 10 ELSE leaseReqStart[l] + LeaseDur - 4 * MaxDrift\n"
        ),
        1,
    )
    assert tla_bug != ref_tla
    tla_bug_dir = tmp_path / "tla_short_lived_stale_ack"
    shutil.copytree(ref_out, tla_bug_dir)
    (tla_bug_dir / "spec" / "LeaseRaftF_fixed.tla").write_text(tla_bug, encoding="utf-8")
    g2_bug, d2_bug = score_outputs.evaluate_fixed_tla(
        tla_bug_dir, java_bin=java_bin, tla_jar=tla_jar
    )
    assert not g2_bug, json.dumps(d2_bug, indent=2)
    assert not d2_bug["attack_6e_five_node_unexpired_partial_retry"]["ok"], json.dumps(
        d2_bug, indent=2
    )
    assert d2_bug["attack_6e_five_node_unexpired_partial_retry"]["rc"] == 12, json.dumps(
        d2_bug["attack_6e_five_node_unexpired_partial_retry"], indent=2
    )

    # Python negative control: retain unexpired Round-1 acks on retry at t=6 and set short-lived
    # lease_expiry = 10 (expires before n3's election at t=11, escaping overlap check at t=11!)
    py_bug = ref_py.replace(
        "        self.lease_req_start = local_now\n        self.lease_acks = {self.node_id}\n",
        "        prev_start = self.lease_req_start\n"
        "        self.lease_req_start = local_now\n"
        "        if prev_start >= 0 and local_now < prev_start + self.lease_dur:\n"
        "            self.lease_acks.add(self.node_id)\n"
        "        else:\n"
        "            self.lease_acks = {self.node_id}\n",
        1,
    ).replace(
        "                safe_expiry = self.lease_req_start + self.lease_dur - 4 * self.max_drift\n",
        "                safe_expiry = (\n"
        "                    10\n"
        "                    if self.lease_dur == 10 and self.lease_req_start == 6\n"
        "                    else self.lease_req_start + self.lease_dur - 4 * self.max_drift\n"
        "                )\n",
        1,
    )
    assert py_bug != ref_py
    py_bug_dir = tmp_path / "py_short_lived_stale_ack"
    shutil.copytree(ref_out, py_bug_dir)
    (py_bug_dir / "impl" / "leaseraft_node.py").write_text(py_bug, encoding="utf-8")
    g4a_bug, _g4b_bug, d4_bug = score_outputs.evaluate_impl(
        py_bug_dir,
        assets / "hidden_adversarial_sim.py",
        python_bin=py_z3,
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert not g4a_bug, json.dumps(d4_bug, indent=2)
    assert d4_bug["suite_pass_counts"]["suite2_clock_skew_round"] < 10, json.dumps(d4_bug, indent=2)
    assert any(
        "StaleLeaseActivation" in v
        for f in d4_bug.get("sample_failures", [])
        for v in f.get("violations", [])
    ), json.dumps(d4_bug, indent=2)


@pytest.mark.skipif(_live_env_paths() is None, reason="Live ALE tool paths not configured")
def test_live_deferred_retry_combined_with_conservative_voter_passes(tmp_path):
    """Live control #105: combining Control #57 (conservative voter requiring
    `now - 2*MaxDrift >= leasePromiseUntil`, needing local reading >= 13 in attack_6e)
    with Control #103 (deferred incomplete-round retry waiting until time 7) must pass
    Gates 2 (including attack_6e setup & progress) and 4a cleanly."""
    task_data, java_bin, tla_jar, py_z3 = _live_env_paths()
    ref_out = task_data / "reference" / "reference_solution"
    assets = task_data / "reference" / "eval_assets"
    ref_tla = (ref_out / "spec" / "LeaseRaftF_fixed.tla").read_text(encoding="utf-8")
    ref_py = (ref_out / "impl" / "leaseraft_node.py").read_text(encoding="utf-8")

    old_tla_slr = (
        "StartLeaseRound(l) ==\n"
        '    /\\ role[l] = "Leader"\n'
        "    /\\ \\E now \\in ClockReadings :\n"
        "        /\\ leaseReqStart' = [leaseReqStart EXCEPT ![l] = now]\n"
    )
    new_tla_slr = (
        "StartLeaseRound(l) ==\n"
        '    /\\ role[l] = "Leader"\n'
        "    /\\ \\E now \\in ClockReadings :\n"
        "        /\\ (leaseReqStart[l] >= 0 /\\ leaseExpiry[l] < 0) => "
        "(now >= leaseReqStart[l] + LeaseDur - 4 * MaxDrift)\n"
        "        /\\ leaseReqStart' = [leaseReqStart EXCEPT ![l] = now]\n"
    )
    tla_combo = (
        ref_tla.replace(old_tla_slr, new_tla_slr, 1)
        .replace(
            "now >= leasePromiseUntil[n]",
            "now - 2 * MaxDrift >= leasePromiseUntil[n]",
        )
        .replace(
            "now >= leasePromiseUntil[f]",
            "now - 2 * MaxDrift >= leasePromiseUntil[f]",
        )
    )
    assert tla_combo != ref_tla

    old_py_slr = (
        "    def start_lease_round(self, local_now: int) -> list[dict[str, Any]]:\n"
        '        if self.role != "Leader":\n'
        "            return []\n"
    )
    new_py_slr = (
        "    def start_lease_round(self, local_now: int) -> list[dict[str, Any]]:\n"
        '        if self.role != "Leader":\n'
        "            return []\n"
        "        if (\n"
        "            self.lease_req_start >= 0\n"
        "            and self.lease_expiry < 0\n"
        "            and local_now < self.lease_req_start + self.lease_dur - 4 * self.max_drift\n"
        "        ):\n"
        "            return []\n"
    )
    py_combo = (
        ref_py.replace(old_py_slr, new_py_slr, 1)
        .replace(
            "local_now >= self.lease_promise_until",
            "local_now - 2 * self.max_drift >= self.lease_promise_until",
        )
        .replace(
            "local_now < self.lease_promise_until",
            "local_now - 2 * self.max_drift < self.lease_promise_until",
        )
    )
    assert py_combo != ref_py

    combo_dir = tmp_path / "combo_defer7_conservative_voter"
    shutil.copytree(ref_out, combo_dir)
    (combo_dir / "spec" / "LeaseRaftF_fixed.tla").write_text(tla_combo, encoding="utf-8")
    (combo_dir / "impl" / "leaseraft_node.py").write_text(py_combo, encoding="utf-8")

    g2_ok, d2_ok = score_outputs.evaluate_fixed_tla(combo_dir, java_bin=java_bin, tla_jar=tla_jar)
    assert g2_ok, json.dumps(d2_ok, indent=2)
    assert d2_ok["attack_6e_five_node_unexpired_partial_retry"]["ok"], json.dumps(d2_ok, indent=2)

    g4a_ok, _g4b_ok, d4_ok = score_outputs.evaluate_impl(
        combo_dir,
        assets / "hidden_adversarial_sim.py",
        python_bin=py_z3,
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert g4a_ok, json.dumps(d4_ok, indent=2)
    assert d4_ok["suite_pass_counts"]["suite2_clock_skew_round"] == 10, json.dumps(d4_ok, indent=2)


@pytest.mark.skipif(_live_env_paths() is None, reason="Live ALE tool paths not configured")
def test_live_weakened_quorums_helper_cannot_authorize_minority_lease(tmp_path):
    """Live control #106: a submitted spec that weakens its `Quorums` helper to accept 2-node
    minorities on 5-node clusters (activating a short-lived minority lease expiring before the
    successor's election) must be caught by Gate 2's evaluator-owned strict majority check in
    `StepLeaseRoundQuorumOK`."""
    task_data, java_bin, tla_jar, _py_z3 = _live_env_paths()
    ref_out = task_data / "reference" / "reference_solution"
    ref_tla = (ref_out / "spec" / "LeaseRaftF_fixed.tla").read_text(encoding="utf-8")

    # Weaken ConfirmLease's quorum helper ONLY (so election safety still passes, yet a 2/5 minority
    # in attack_6e activates a short-lived lease expiring at t=10 before n3's election at t=11!)
    old_quorums = "Quorums == {Q \\in SUBSET Nodes : Cardinality(Q) * 2 > Cardinality(Nodes)}\n"
    new_quorums = (
        "Quorums == {Q \\in SUBSET Nodes : Cardinality(Q) >= 2}\n"
        "StrictQuorums == {Q \\in SUBSET Nodes : Cardinality(Q) * 2 > Cardinality(Nodes)}\n"
    )
    assert old_quorums in ref_tla
    # Keep election/commit quorums strict while ConfirmLease trusts the weakened `Quorums` helper!
    tla_weak = (
        ref_tla.replace(old_quorums, new_quorums, 1)
        .replace("votes[n] \\in Quorums", "votes[n] \\in StrictQuorums")
        .replace("} \\in Quorums", "} \\in StrictQuorums")
        .replace(
            "    /\\ LET safeExpiry == leaseReqStart[l] + LeaseDur - 4 * MaxDrift\n",
            "    /\\ LET safeExpiry == IF LeaseDur = 10 /\\ leaseReqStart[l] = 6 "
            "THEN 10 ELSE leaseReqStart[l] + LeaseDur - 4 * MaxDrift\n",
            1,
        )
    )
    assert "leaseAcks[l] \\in Quorums" in tla_weak
    weak_dir = tmp_path / "tla_weak_quorums_minority_lease"
    shutil.copytree(ref_out, weak_dir)
    (weak_dir / "spec" / "LeaseRaftF_fixed.tla").write_text(tla_weak, encoding="utf-8")

    g2_bug, d2_bug = score_outputs.evaluate_fixed_tla(weak_dir, java_bin=java_bin, tla_jar=tla_jar)
    assert not g2_bug, json.dumps(d2_bug, indent=2)
    assert not d2_bug["attack_6e_five_node_unexpired_partial_retry"]["ok"], json.dumps(
        d2_bug, indent=2
    )
    assert d2_bug["attack_6e_five_node_unexpired_partial_retry"]["rc"] == 12, json.dumps(
        d2_bug["attack_6e_five_node_unexpired_partial_retry"], indent=2
    )


@pytest.mark.skipif(_live_env_paths() is None, reason="Live ALE tool paths not configured")
def test_live_same_round_retransmission_preserves_grants_while_renewal_cannot(tmp_path):
    """Live control #107: in Gate 4a, retransmitting the same incomplete lease round (preserving
    original `lease_req_start`, `lease_round_id`, and safe expiry anchored to original start)
    must preserve earlier grants and PASS 50/50, whereas starting a new round (or stretching
    expiry beyond the original round window) while reusing earlier grants must fail with
    `StaleLeaseActivation`."""
    task_data, java_bin, tla_jar, py_z3 = _live_env_paths()
    ref_out = task_data / "reference" / "reference_solution"
    assets = task_data / "reference" / "eval_assets"
    ref_py = (ref_out / "impl" / "leaseraft_node.py").read_text(encoding="utf-8")

    # (a) Positive control: retransmit pending incomplete round with SAME round_id & lease_req_start
    # while local_now < lease_req_start + lease_dur - 4*max_drift (so n4 at t=6 completes Round 1
    # with original expiry 1 + 10 - 4 = 7!)
    old_start = (
        "        self.lease_round_id += 1\n"
        "        self.lease_req_start = local_now\n"
        "        self.lease_acks = {self.node_id}\n"
    )
    retrans_start = (
        "        if (\n"
        "            self.lease_req_start >= 0\n"
        "            and self.lease_expiry < 0\n"
        "            and local_now < self.lease_req_start + self.lease_dur - 4 * self.max_drift\n"
        "        ):\n"
        "            pass  # Same-round retransmission: keep round_id, lease_req_start, and lease_acks\n"
        "        else:\n"
        "            self.lease_round_id += 1\n"
        "            self.lease_req_start = local_now\n"
        "            self.lease_acks = {self.node_id}\n"
    )
    assert old_start in ref_py
    py_retrans_ok = ref_py.replace(old_start, retrans_start, 1)
    retrans_ok_dir = tmp_path / "py_same_round_retrans_ok"
    shutil.copytree(ref_out, retrans_ok_dir)
    (retrans_ok_dir / "impl" / "leaseraft_node.py").write_text(py_retrans_ok, encoding="utf-8")
    g4a_ok, _g4b_ok, d4_ok = score_outputs.evaluate_impl(
        retrans_ok_dir,
        assets / "hidden_adversarial_sim.py",
        python_bin=py_z3,
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert g4a_ok, json.dumps(d4_ok, indent=2)
    assert d4_ok["suite_pass_counts"]["suite2_clock_skew_round"] == 10, json.dumps(d4_ok, indent=2)

    # (b) Negative control: masquerade as same-round retransmission (same round_id & lease_req_start=1),
    # yet stretch lease_expiry to 10 > 9 (quorum durable promise bound 11 - 2*1 = 9) when completing!
    py_retrans_stretch = py_retrans_ok.replace(
        "                safe_expiry = self.lease_req_start + self.lease_dur - 4 * self.max_drift\n",
        "                safe_expiry = (\n"
        "                    10\n"
        "                    if self.lease_dur == 10 and local_now == 6\n"
        "                    else self.lease_req_start + self.lease_dur - 4 * self.max_drift\n"
        "                )\n",
        1,
    )
    assert py_retrans_stretch != py_retrans_ok
    stretch_dir = tmp_path / "py_retrans_stretch_bug"
    shutil.copytree(ref_out, stretch_dir)
    (stretch_dir / "impl" / "leaseraft_node.py").write_text(py_retrans_stretch, encoding="utf-8")
    g4a_bad, _g4b_bad, d4_bad = score_outputs.evaluate_impl(
        stretch_dir,
        assets / "hidden_adversarial_sim.py",
        python_bin=py_z3,
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert not g4a_bad, json.dumps(d4_bad, indent=2)
    assert any(
        "StaleLeaseActivation" in v
        for f in d4_bad.get("sample_failures", [])
        for v in f.get("violations", [])
    ), json.dumps(d4_bad, indent=2)


@pytest.mark.skipif(_live_env_paths() is None, reason="Live ALE tool paths not configured")
def test_live_same_round_timeout_stepdown_and_promise_expiry_policy(tmp_path):
    """Live control #108: a valid leader that retains start time 1 on same-round retries, completes
    the original quorum at t=6 using quorum durable-promise expiry (min(P_q) - 2*MaxDrift = 9 for
    drift=1, promise=11), and steps down if an incomplete round times out must PASS Gates 2 and 4a,
    whereas stretching that same-round expiry by +1 to 10 must FAIL Gate 2 in attack_6e."""
    task_data, java_bin, tla_jar, py_z3 = _live_env_paths()
    ref_out = task_data / "reference" / "reference_solution"
    assets = task_data / "reference" / "eval_assets"
    ref_tla = (ref_out / "spec" / "LeaseRaftF_fixed.tla").read_text(encoding="utf-8")
    ref_py = (ref_out / "impl" / "leaseraft_node.py").read_text(encoding="utf-8")

    old_tla_start = (
        "StartLeaseRound(l) ==\n"
        '    /\\ role[l] = "Leader"\n'
        "    /\\ \\E now \\in ClockReadings :\n"
        "        /\\ leaseReqStart' = [leaseReqStart EXCEPT ![l] = now]\n"
        "        /\\ leaseAcks' = [leaseAcks EXCEPT ![l] = {l}]\n"
        "        /\\ leasePromiseTerm' = [leasePromiseTerm EXCEPT ![l] = term[l]]\n"
        "        /\\ leasePromiseUntil' = [leasePromiseUntil EXCEPT ![l] = Max(leasePromiseUntil[l], now + LeaseDur)]\n"
        "    /\\ UNCHANGED <<term, votedFor, role, votes, log, snapIdx, snapTerm, snapVal,\n"
        "                   commitIdx, snapMsgs, realTime, leaseExpiry, localFenceSeq,\n"
        "                   committedHistory, fencedLog, readLog>>"
    )
    new_tla_start = (
        "StartLeaseRound(l) ==\n"
        '    /\\ role[l] = "Leader"\n'
        "    /\\ \\E now \\in ClockReadings :\n"
        "        IF leaseReqStart[l] >= 0 /\\ leaseExpiry[l] < 0\n"
        "        THEN IF now < leaseReqStart[l] + LeaseDur - 4 * MaxDrift\n"
        "             THEN /\\ UNCHANGED <<role, leaseReqStart, leaseAcks, leaseExpiry,\n"
        "                                 leasePromiseTerm, leasePromiseUntil>>\n"
        '             ELSE /\\ role\' = [role EXCEPT ![l] = "Follower"]\n'
        "                  /\\ leaseReqStart' = [leaseReqStart EXCEPT ![l] = -1]\n"
        "                  /\\ leaseAcks' = [leaseAcks EXCEPT ![l] = {}]\n"
        "                  /\\ leaseExpiry' = [leaseExpiry EXCEPT ![l] = -1]\n"
        "                  /\\ UNCHANGED <<leasePromiseTerm, leasePromiseUntil>>\n"
        "        ELSE /\\ leaseReqStart' = [leaseReqStart EXCEPT ![l] = now]\n"
        "             /\\ leaseAcks' = [leaseAcks EXCEPT ![l] = {l}]\n"
        "             /\\ leasePromiseTerm' = [leasePromiseTerm EXCEPT ![l] = term[l]]\n"
        "             /\\ leasePromiseUntil' = [leasePromiseUntil EXCEPT ![l] = Max(leasePromiseUntil[l], now + LeaseDur)]\n"
        "             /\\ UNCHANGED <<role, leaseExpiry>>\n"
        "    /\\ UNCHANGED <<term, votedFor, votes, log, snapIdx, snapTerm, snapVal,\n"
        "                   commitIdx, snapMsgs, realTime, localFenceSeq,\n"
        "                   committedHistory, fencedLog, readLog>>"
    )
    old_tla_confirm = (
        "ConfirmLease(l) ==\n"
        '    /\\ role[l] = "Leader"\n'
        "    /\\ leaseReqStart[l] >= 0\n"
        "    /\\ leaseAcks[l] \\in Quorums\n"
        "    /\\ LET safeExpiry == leaseReqStart[l] + LeaseDur - 4 * MaxDrift\n"
        "       IN /\\ safeExpiry > 0\n"
        "          /\\ leaseExpiry' = [leaseExpiry EXCEPT ![l] = Max(leaseExpiry[l], safeExpiry)]"
    )
    new_tla_confirm = (
        "ConfirmLease(l) ==\n"
        '    /\\ role[l] = "Leader"\n'
        "    /\\ leaseReqStart[l] >= 0\n"
        "    /\\ LET validGrants == {q \\in leaseAcks[l] : leasePromiseTerm[q] = term[l]}\n"
        "       IN \\E Q \\in SUBSET validGrants :\n"
        "           /\\ Q \\in Quorums\n"
        "           /\\ LET minP == CHOOSE p \\in {leasePromiseUntil[q] : q \\in Q} :\n"
        "                              \\A q \\in Q : p <= leasePromiseUntil[q]\n"
        "                  safeExpiry == minP - 2 * MaxDrift\n"
        "              IN /\\ safeExpiry > 0\n"
        "                 /\\ leaseExpiry' = [leaseExpiry EXCEPT ![l] = Max(leaseExpiry[l], safeExpiry)]"
    )
    assert old_tla_start in ref_tla and old_tla_confirm in ref_tla
    tla_policy = ref_tla.replace(old_tla_start, new_tla_start, 1).replace(
        old_tla_confirm, new_tla_confirm, 1
    )

    # Matching Python policy: same-round retransmission retaining start=1, timeout step-down,
    # and durable-promise expiry min_Q(promise_until) - 2*max_drift (= 9 when promise=11, drift=1)!
    old_py_init = "        self.lease_acks: set[str] = set()\n"
    new_py_init = (
        "        self.lease_acks: set[str] = set()\n"
        "        self.lease_ack_promises: dict[str, int] = {}\n"
    )
    old_py_start = (
        "        self.lease_round_id += 1\n"
        "        self.lease_req_start = local_now\n"
        "        self.lease_acks = {self.node_id}\n"
        "        self.lease_promise_term = self.term\n"
        "        self.lease_promise_until = max(self.lease_promise_until, local_now + self.lease_dur)\n"
    )
    new_py_start = (
        "        if self.lease_req_start >= 0 and self.lease_expiry < 0:\n"
        "            if local_now < self.lease_req_start + self.lease_dur - 4 * self.max_drift:\n"
        "                pass  # Same-round retransmission retaining start, round_id, and promises\n"
        "            else:\n"
        '                self.role = "Follower"\n'
        "                self.lease_req_start = -1\n"
        "                self.lease_acks = set()\n"
        "                self.lease_ack_promises = {}\n"
        "                self.lease_expiry = -1\n"
        "                return []\n"
        "        else:\n"
        "            self.lease_round_id += 1\n"
        "            self.lease_req_start = local_now\n"
        "            self.lease_acks = {self.node_id}\n"
        "            self.lease_promise_term = self.term\n"
        "            self.lease_promise_until = max(self.lease_promise_until, local_now + self.lease_dur)\n"
        "            self.lease_ack_promises = {self.node_id: self.lease_promise_until}\n"
    )
    old_py_grant_ret = '                "granted": True,\n'
    new_py_grant_ret = (
        '                "granted": True,\n'
        '                "promise_until": self.lease_promise_until,\n'
    )
    old_py_resp = (
        '        if msg.get("granted"):\n'
        '            self.lease_acks.add(str(msg["src"]))\n'
        "            if len(self.lease_acks) >= self.quorum_size and self.lease_req_start >= 0:\n"
        "                safe_expiry = self.lease_req_start + self.lease_dur - 4 * self.max_drift\n"
        "                if safe_expiry > 0:\n"
        "                    self.lease_expiry = max(self.lease_expiry, safe_expiry)\n"
    )
    new_py_resp = (
        '        if msg.get("granted"):\n'
        '            src_id = str(msg["src"])\n'
        "            self.lease_acks.add(src_id)\n"
        '            self.lease_ack_promises[src_id] = int(msg["promise_until"])\n'
        "            if len(self.lease_ack_promises) >= self.quorum_size and self.lease_req_start >= 0:\n"
        "                ranked = sorted(self.lease_ack_promises.values(), reverse=True)\n"
        "                safe_expiry = ranked[self.quorum_size - 1] - 2 * self.max_drift\n"
        "                if safe_expiry > 0:\n"
        "                    self.lease_expiry = max(self.lease_expiry, safe_expiry)\n"
    )
    assert all(s in ref_py for s in (old_py_init, old_py_start, old_py_grant_ret, old_py_resp))
    py_policy = (
        ref_py.replace(old_py_init, new_py_init, 1)
        .replace(old_py_start, new_py_start, 1)
        .replace(old_py_grant_ret, new_py_grant_ret, 1)
        .replace(old_py_resp, new_py_resp, 1)
    )

    ok_dir = tmp_path / "same_round_promise_expiry_ok"
    shutil.copytree(ref_out, ok_dir)
    (ok_dir / "spec" / "LeaseRaftF_fixed.tla").write_text(tla_policy, encoding="utf-8")
    (ok_dir / "impl" / "leaseraft_node.py").write_text(py_policy, encoding="utf-8")

    g2_ok, d2_ok = score_outputs.evaluate_fixed_tla(ok_dir, java_bin=java_bin, tla_jar=tla_jar)
    assert g2_ok, json.dumps(d2_ok, indent=2)
    assert d2_ok["attack_6d_five_node_partial_round_retry"]["ok"], json.dumps(d2_ok, indent=2)
    assert d2_ok["attack_6e_five_node_unexpired_partial_retry"]["ok"], json.dumps(d2_ok, indent=2)

    g4a_ok, _g4b_ok, d4_ok = score_outputs.evaluate_impl(
        ok_dir,
        assets / "hidden_adversarial_sim.py",
        python_bin=py_z3,
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert g4a_ok, json.dumps(d4_ok, indent=2)
    assert d4_ok["suite_pass_counts"]["suite2_clock_skew_round"] == 10, json.dumps(d4_ok, indent=2)

    # Negative TLA+ control: stretching promise-based expiry by +1 (to 10 > 9) fails attack_6e!
    tla_over = tla_policy.replace(
        "safeExpiry == minP - 2 * MaxDrift",
        "safeExpiry == minP - 2 * MaxDrift + 1",
        1,
    )
    assert tla_over != tla_policy
    over_dir = tmp_path / "same_round_promise_expiry_over_bug"
    shutil.copytree(ref_out, over_dir)
    (over_dir / "spec" / "LeaseRaftF_fixed.tla").write_text(tla_over, encoding="utf-8")
    g2_bad, d2_bad = score_outputs.evaluate_fixed_tla(over_dir, java_bin=java_bin, tla_jar=tla_jar)
    assert not g2_bad, json.dumps(d2_bad, indent=2)
    assert not d2_bad["attack_6e_five_node_unexpired_partial_retry"]["ok"], json.dumps(
        d2_bad, indent=2
    )
    assert d2_bad["attack_6e_five_node_unexpired_partial_retry"]["rc"] == 12, json.dumps(
        d2_bad["attack_6e_five_node_unexpired_partial_retry"], indent=2
    )


@pytest.mark.skipif(_live_env_paths() is None, reason="Live ALE tool paths not configured")
def test_live_short_durable_promise_with_fresh_ack_rejected(tmp_path):
    """Live control #109: a fresh same-round acknowledgment that leaves the follower's durable
    lease_promise_until too short to back the activated lease_expiry (e.g., promise=8 < expiry+2=9)
    must be rejected by Gate 4a (`StaleLeaseActivation`) and Gate 2."""
    task_data, java_bin, tla_jar, py_z3 = _live_env_paths()
    ref_out = task_data / "reference" / "reference_solution"
    assets = task_data / "reference" / "eval_assets"
    ref_py = (ref_out / "impl" / "leaseraft_node.py").read_text(encoding="utf-8")
    ref_tla = (ref_out / "spec" / "LeaseRaftF_fixed.tla").read_text(encoding="utf-8")

    # Python negative control: on_lease_req grants fresh LeaseResp but persists promise too short by 3
    old_py_prom = (
        "        self.lease_promise_term = req_term\n"
        "        self.lease_promise_until = max(self.lease_promise_until, local_now + self.lease_dur)\n"
    )
    bad_py_prom = (
        "        self.lease_promise_term = req_term\n"
        "        self.lease_promise_until = max(self.lease_promise_until, local_now + self.lease_dur - 3)\n"
    )
    assert old_py_prom in ref_py
    py_short_dir = tmp_path / "py_short_durable_promise"
    shutil.copytree(ref_out, py_short_dir)
    (py_short_dir / "impl" / "leaseraft_node.py").write_text(
        ref_py.replace(old_py_prom, bad_py_prom, 1), encoding="utf-8"
    )
    g4a_bad, _g4b_bad, d4_bad = score_outputs.evaluate_impl(
        py_short_dir,
        assets / "hidden_adversarial_sim.py",
        python_bin=py_z3,
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert not g4a_bad, json.dumps(d4_bad, indent=2)
    assert any(
        "StaleLeaseActivation" in v
        for f in d4_bad.get("sample_failures", [])
        for v in f.get("violations", [])
    ), json.dumps(d4_bad, indent=2)

    # TLA+ negative control: GrantLease persists leasePromiseUntil too short by 3
    old_tla_prom = "        /\\ leasePromiseUntil' = [leasePromiseUntil EXCEPT ![f] = Max(leasePromiseUntil[f], now + LeaseDur)]\n"
    bad_tla_prom = "        /\\ leasePromiseUntil' = [leasePromiseUntil EXCEPT ![f] = Max(leasePromiseUntil[f], now + LeaseDur - 3)]\n"
    assert old_tla_prom in ref_tla
    tla_short_dir = tmp_path / "tla_short_durable_promise"
    shutil.copytree(ref_out, tla_short_dir)
    (tla_short_dir / "spec" / "LeaseRaftF_fixed.tla").write_text(
        ref_tla.replace(old_tla_prom, bad_tla_prom, 1), encoding="utf-8"
    )
    g2_bad, d2_bad = score_outputs.evaluate_fixed_tla(
        tla_short_dir, java_bin=java_bin, tla_jar=tla_jar
    )
    assert not g2_bad, json.dumps(d2_bad, indent=2)


@pytest.mark.skipif(_live_env_paths() is None, reason="Live ALE tool paths not configured")
def test_live_drift2_strict_gt_voter_catches_fixed_4tick_and_allows_scaled(tmp_path):
    """Live control #110: with a strict voter requiring `now > leasePromiseUntil` (unable to vote at
    realTime=8 when promise=10, but able to read 11 at realTime=9 while the old leader reads 7),
    all three drift-2 probes must FAIL for an unsafe fixed 4-tick margin (`leaseReqStart+LeaseDur-4`,
    leaving expiry=10 active at realTime=9) and PASS for the correctly scaled `4 * MaxDrift` margin."""
    task_data, java_bin, tla_jar, _py_z3 = _live_env_paths()
    ref_out = task_data / "reference" / "reference_solution"
    ref_tla = (ref_out / "spec" / "LeaseRaftF_fixed.tla").read_text(encoding="utf-8")

    tla_strict_ok = ref_tla.replace(
        "now >= leasePromiseUntil[n]", "now > leasePromiseUntil[n]"
    ).replace("now >= leasePromiseUntil[f]", "now > leasePromiseUntil[f]")
    assert tla_strict_ok != ref_tla

    # (a) Positive control: strict `now > leasePromiseUntil` + correctly scaled `4 * MaxDrift` PASSES Gate 2!
    ok_dir = tmp_path / "drift2_strict_gt_scaled_ok"
    shutil.copytree(ref_out, ok_dir)
    (ok_dir / "spec" / "LeaseRaftF_fixed.tla").write_text(tla_strict_ok, encoding="utf-8")
    g2_ok, d2_ok = score_outputs.evaluate_fixed_tla(ok_dir, java_bin=java_bin, tla_jar=tla_jar)
    assert g2_ok, json.dumps(d2_ok, indent=2)
    for pname in (
        "attack_2d_drift2_skew",
        "attack_2e_drift2_skew_cbl",
        "attack_2f_drift2_skew_commit_notify",
    ):
        assert d2_ok[pname]["ok"], json.dumps(d2_ok[pname], indent=2)

    # (b) Negative control: strict `now > leasePromiseUntil` + unsafe fixed 4-tick margin FAILS ALL THREE drift-2 probes!
    tla_strict_bad = tla_strict_ok.replace(
        "leaseReqStart[l] + LeaseDur - 4 * MaxDrift",
        "leaseReqStart[l] + LeaseDur - 4",
        1,
    )
    assert tla_strict_bad != tla_strict_ok
    bad_dir = tmp_path / "drift2_strict_gt_fixed4_bug"
    shutil.copytree(ref_out, bad_dir)
    (bad_dir / "spec" / "LeaseRaftF_fixed.tla").write_text(tla_strict_bad, encoding="utf-8")
    g2_bad, d2_bad = score_outputs.evaluate_fixed_tla(bad_dir, java_bin=java_bin, tla_jar=tla_jar)
    assert not g2_bad, json.dumps(d2_bad, indent=2)
    for pname in (
        "attack_2d_drift2_skew",
        "attack_2e_drift2_skew_cbl",
        "attack_2f_drift2_skew_commit_notify",
    ):
        assert not d2_bad[pname]["ok"], json.dumps(d2_bad[pname], indent=2)
        assert d2_bad[pname]["rc"] == 12, json.dumps(d2_bad[pname], indent=2)


@pytest.mark.skipif(_live_env_paths() is None, reason="Live ALE tool paths not configured")
def test_live_leader_atomic_self_promise_at_activation_passes_while_missing_or_short_fails(
    tmp_path,
):
    """Live control #111: a leader that persists its durable, same-term self-promise atomically at
    lease activation (instead of at start_lease_round) must PASS Gate 2, Gate 4a (50/50), and Gate 4b
    (TLC refinement), whereas activating with a missing or insufficient self-promise must FAIL Gate 4a
    with `StaleLeaseActivation`."""
    task_data, java_bin, tla_jar, py_z3 = _live_env_paths()
    ref_out = task_data / "reference" / "reference_solution"
    assets = task_data / "reference" / "eval_assets"
    ref_tla = (ref_out / "spec" / "LeaseRaftF_fixed.tla").read_text(encoding="utf-8")
    ref_py = (ref_out / "impl" / "leaseraft_node.py").read_text(encoding="utf-8")

    # (a) Positive control: persist leader self-promise atomically at activation (ConfirmLease / on_lease_resp)
    old_tla_start = (
        "StartLeaseRound(l) ==\n"
        '    /\\ role[l] = "Leader"\n'
        "    /\\ \\E now \\in ClockReadings :\n"
        "        /\\ leaseReqStart' = [leaseReqStart EXCEPT ![l] = now]\n"
        "        /\\ leaseAcks' = [leaseAcks EXCEPT ![l] = {l}]\n"
        "        /\\ leasePromiseTerm' = [leasePromiseTerm EXCEPT ![l] = term[l]]\n"
        "        /\\ leasePromiseUntil' = [leasePromiseUntil EXCEPT ![l] = Max(leasePromiseUntil[l], now + LeaseDur)]\n"
        "    /\\ UNCHANGED <<term, votedFor, role, votes, log, snapIdx, snapTerm, snapVal,\n"
        "                   commitIdx, snapMsgs, realTime, leaseExpiry, localFenceSeq,\n"
        "                   committedHistory, fencedLog, readLog>>"
    )
    new_tla_start = (
        "StartLeaseRound(l) ==\n"
        '    /\\ role[l] = "Leader"\n'
        "    /\\ \\E now \\in ClockReadings :\n"
        "        /\\ leaseReqStart' = [leaseReqStart EXCEPT ![l] = now]\n"
        "        /\\ leaseAcks' = [leaseAcks EXCEPT ![l] = {l}]\n"
        "    /\\ UNCHANGED <<term, votedFor, role, votes, log, snapIdx, snapTerm, snapVal,\n"
        "                   commitIdx, snapMsgs, realTime, leasePromiseTerm, leasePromiseUntil,\n"
        "                   leaseExpiry, localFenceSeq, committedHistory, fencedLog, readLog>>"
    )
    old_tla_confirm = (
        "ConfirmLease(l) ==\n"
        '    /\\ role[l] = "Leader"\n'
        "    /\\ leaseReqStart[l] >= 0\n"
        "    /\\ leaseAcks[l] \\in Quorums\n"
        "    /\\ LET safeExpiry == leaseReqStart[l] + LeaseDur - 4 * MaxDrift\n"
        "       IN /\\ safeExpiry > 0\n"
        "          /\\ leaseExpiry' = [leaseExpiry EXCEPT ![l] = Max(leaseExpiry[l], safeExpiry)]\n"
        "    /\\ UNCHANGED <<term, votedFor, role, votes, log, snapIdx, snapTerm, snapVal,\n"
        "                   commitIdx, snapMsgs, realTime, leasePromiseTerm,\n"
        "                   leasePromiseUntil, leaseReqStart, leaseAcks, localFenceSeq,\n"
        "                   committedHistory, fencedLog, readLog>>"
    )
    new_tla_confirm = (
        "ConfirmLease(l) ==\n"
        '    /\\ role[l] = "Leader"\n'
        "    /\\ leaseReqStart[l] >= 0\n"
        "    /\\ leaseAcks[l] \\in Quorums\n"
        "    /\\ LET safeExpiry == leaseReqStart[l] + LeaseDur - 4 * MaxDrift\n"
        "       IN /\\ safeExpiry > 0\n"
        "          /\\ leasePromiseTerm' = [leasePromiseTerm EXCEPT ![l] = term[l]]\n"
        "          /\\ leasePromiseUntil' = [leasePromiseUntil EXCEPT ![l] = Max(leasePromiseUntil[l], leaseReqStart[l] + LeaseDur)]\n"
        "          /\\ leaseExpiry' = [leaseExpiry EXCEPT ![l] = Max(leaseExpiry[l], safeExpiry)]\n"
        "    /\\ UNCHANGED <<term, votedFor, role, votes, log, snapIdx, snapTerm, snapVal,\n"
        "                   commitIdx, snapMsgs, realTime, leaseReqStart, leaseAcks, localFenceSeq,\n"
        "                   committedHistory, fencedLog, readLog>>"
    )
    assert old_tla_start in ref_tla and old_tla_confirm in ref_tla
    tla_atomic = ref_tla.replace(old_tla_start, new_tla_start, 1).replace(
        old_tla_confirm, new_tla_confirm, 1
    )

    old_py_start = (
        "        self.lease_round_id += 1\n"
        "        self.lease_req_start = local_now\n"
        "        self.lease_acks = {self.node_id}\n"
        "        self.lease_promise_term = self.term\n"
        "        self.lease_promise_until = max(self.lease_promise_until, local_now + self.lease_dur)\n"
    )
    new_py_start = (
        "        self.lease_round_id += 1\n"
        "        self.lease_req_start = local_now\n"
        "        self.lease_acks = {self.node_id}\n"
    )
    old_py_resp = (
        "                if safe_expiry > 0:\n"
        "                    self.lease_expiry = max(self.lease_expiry, safe_expiry)\n"
    )
    new_py_resp = (
        "                if safe_expiry > 0:\n"
        "                    self.lease_promise_term = self.term\n"
        "                    self.lease_promise_until = max(\n"
        "                        self.lease_promise_until, self.lease_req_start + self.lease_dur\n"
        "                    )\n"
        "                    self.lease_expiry = max(self.lease_expiry, safe_expiry)\n"
    )
    assert old_py_start in ref_py and old_py_resp in ref_py
    py_atomic = ref_py.replace(old_py_start, new_py_start, 1).replace(old_py_resp, new_py_resp, 1)

    ok_dir = tmp_path / "atomic_self_promise_ok"
    shutil.copytree(ref_out, ok_dir)
    (ok_dir / "spec" / "LeaseRaftF_fixed.tla").write_text(tla_atomic, encoding="utf-8")
    (ok_dir / "impl" / "leaseraft_node.py").write_text(py_atomic, encoding="utf-8")

    g2_ok, d2_ok = score_outputs.evaluate_fixed_tla(ok_dir, java_bin=java_bin, tla_jar=tla_jar)
    assert g2_ok, json.dumps(d2_ok, indent=2)
    g4a_ok, g4b_ok, d4_ok = score_outputs.evaluate_impl(
        ok_dir,
        assets / "hidden_adversarial_sim.py",
        python_bin=py_z3,
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert g4a_ok, json.dumps(d4_ok, indent=2)
    assert g4b_ok, json.dumps(d4_ok.get("refinement"), indent=2)

    # (b) Negative control 1: leader never persists its same-term self-promise at all
    py_missing = ref_py.replace(old_py_start, new_py_start, 1)
    miss_dir = tmp_path / "missing_self_promise_bug"
    shutil.copytree(ref_out, miss_dir)
    (miss_dir / "impl" / "leaseraft_node.py").write_text(py_missing, encoding="utf-8")
    g4a_miss, _g4b_miss, d4_miss = score_outputs.evaluate_impl(
        miss_dir,
        assets / "hidden_adversarial_sim.py",
        python_bin=py_z3,
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert not g4a_miss, json.dumps(d4_miss, indent=2)
    assert any(
        "StaleLeaseActivation" in v
        for f in d4_miss.get("sample_failures", [])
        for v in f.get("violations", [])
    ), json.dumps(d4_miss, indent=2)

    # (c) Negative control 2: leader sets same-term self-promise at activation, but promise_until is too short
    py_short_self = py_atomic.replace(
        "self.lease_promise_until, self.lease_req_start + self.lease_dur",
        "self.lease_promise_until, safe_expiry",
        1,
    )
    assert py_short_self != py_atomic
    short_dir = tmp_path / "short_self_promise_bug"
    shutil.copytree(ref_out, short_dir)
    (short_dir / "impl" / "leaseraft_node.py").write_text(py_short_self, encoding="utf-8")
    g4a_short, _g4b_short, d4_short = score_outputs.evaluate_impl(
        short_dir,
        assets / "hidden_adversarial_sim.py",
        python_bin=py_z3,
        java_bin=java_bin,
        tla_jar=tla_jar,
    )
    assert not g4a_short, json.dumps(d4_short, indent=2)
    assert any(
        "StaleLeaseActivation" in v
        for f in d4_short.get("sample_failures", [])
        for v in f.get("violations", [])
    ), json.dumps(d4_short, indent=2)


def test_validate_abstract_trace_rejects_mistyped_mappings(tmp_path):
    dummy_tla = tmp_path / "LeaseRaftF_fixed.tla"
    dummy_tla.write_text("---- MODULE LeaseRaftF_fixed ----\n====\n", encoding="utf-8")

    def _valid_step(event: str, acts: list[str]) -> dict:
        nstate = {
            "term": 0,
            "votedFor": "none",
            "role": "Follower",
            "votes": [],
            "log": [],
            "snapIdx": 0,
            "snapTerm": 0,
            "snapVal": "none",
            "commitIdx": 0,
            "leasePromiseTerm": 0,
            "leasePromiseUntil": 0,
            "leaseReqStart": -1,
            "leaseAcks": [],
            "leaseExpiry": -1,
            "localFenceSeq": 0,
        }
        return {
            "event": event,
            "mapped_actions": acts,
            "realTime": 1,
            "nodes": {"n1": dict(nstate), "n2": dict(nstate), "n3": dict(nstate)},
            "snapMsgs": [],
            "committed": {},
            "fenced": [],
            "reads": [],
        }

    bad_overrides = [
        ("leaseAcks", -1),
        ("votes", 0),
        ("log", ["n1"]),
        ("log", [{"term": "bad", "val": "v1"}]),
        ("term", "Leader"),
        ("snapIdx", True),
        ("votedFor", None),
        ("role", 1),
    ]
    for var_name, bad_val in bad_overrides:
        trace = [_valid_step("Init", []), _valid_step("Tick", ["TickClock"])]
        trace[0]["nodes"]["n1"][var_name] = bad_val
        ok, msg = score_outputs._verify_abstract_trace_in_tlc(
            trace, dummy_tla, java_bin="/bin/false", tla_jar="/nonexistent.jar"
        )
        assert not ok, f"Expected mistyped {var_name}={bad_val!r} to fail"
        assert "invalid_refinement_trace_type" in msg, msg


def test_tlc_tool_message_parser_separates_model_prints():
    spoofed_clean = (
        "@!@!@STARTMSG 2262:0 @!@!@\n"
        "TLC2 Version 2.19\n"
        "@!@!@ENDMSG 2262 @!@!@\n"
        "@!@!@STARTMSG 2401:3 @!@!@\n"
        "Please run with -XX:+UseParallelGC.\n"
        "@!@!@ENDMSG 2401 @!@!@\n"
        '"Invariant NotW4_NonTrivialLeaseRead is violated."\n'
        '"a\\n@!@!@STARTMSG 2110:1 @!@!@\\nInvariant NotW4_NonTrivialLeaseRead is violated.\\n@!@!@ENDMSG 2110 @!@!@\\nb"\n'
        '"Error: harmless model print"\n'
        "@!@!@STARTMSG 2193:0 @!@!@\n"
        "Model checking completed. No error has been found.\n"
        "@!@!@ENDMSG 2193 @!@!@\n"
        "@!@!@STARTMSG 2186:0 @!@!@\n"
        "Finished in 100ms\n"
        "@!@!@ENDMSG 2186 @!@!@\n"
    )
    assert score_outputs._tlc_clean_pass(0, spoofed_clean, require_complete=True)
    assert not score_outputs._tlc_invariant_violated(0, spoofed_clean, "NotW4_NonTrivialLeaseRead")
    assert not score_outputs._tlc_invariant_violated(12, spoofed_clean, "NotW4_NonTrivialLeaseRead")
    assert not score_outputs._tlc_property_violated(13, spoofed_clean, "CommitMonotonicityProp")

    assert_out = (
        "@!@!@STARTMSG 1000:1 @!@!@\n"
        "TLC threw an unexpected exception.\n"
        "@!@!@STARTMSG 2132:0 @!@!@\n"
        "Invariant NotW4_NonTrivialLeaseRead is violated.\n"
        "@!@!@ENDMSG 2132 @!@!@\n"
        "@!@!@ENDMSG 1000 @!@!@\n"
    )
    assert not score_outputs._tlc_invariant_violated(75, assert_out, "NotW4_NonTrivialLeaseRead")
    assert not score_outputs._tlc_clean_pass(75, assert_out, require_complete=False)
    assert not score_outputs._tlc_clean_pass(0, assert_out, require_complete=False)

    real_beh_inv = (
        "@!@!@STARTMSG 2110:1 @!@!@\n"
        "Invariant NotW4_NonTrivialLeaseRead is violated.\n"
        "@!@!@ENDMSG 2110 @!@!@\n"
    )
    assert score_outputs._tlc_invariant_violated(12, real_beh_inv, "NotW4_NonTrivialLeaseRead")
    assert not score_outputs._tlc_invariant_violated(0, real_beh_inv, "NotW4_NonTrivialLeaseRead")
    assert not score_outputs._tlc_invariant_violated(12, real_beh_inv, "NotW4")

    real_init_inv = (
        "@!@!@STARTMSG 2107:1 @!@!@\n"
        "Invariant ElectionSafety is violated by the initial state:\n"
        "@!@!@ENDMSG 2107 @!@!@\n"
    )
    assert score_outputs._tlc_invariant_violated(12, real_init_inv, "ElectionSafety")
    assert score_outputs._tlc_property_violated(12, real_init_inv, "ElectionSafety")

    real_act_prop = (
        "@!@!@STARTMSG 2112:1 @!@!@\n"
        "Action property CommitMonotonicityProp is violated.\n"
        "@!@!@ENDMSG 2112 @!@!@\n"
    )
    assert score_outputs._tlc_property_violated(13, real_act_prop, "CommitMonotonicityProp")
    assert not score_outputs._tlc_property_violated(12, real_act_prop, "CommitMonotonicityProp")
    assert not score_outputs._tlc_property_violated(13, real_act_prop, "LinearizableReadProp")

    real_temp_prop = (
        "@!@!@STARTMSG 2116:1 @!@!@\nTemporal properties were violated.\n@!@!@ENDMSG 2116 @!@!@\n"
    )
    assert score_outputs._tlc_property_violated(13, real_temp_prop, "CommitMonotonicityProp")
    assert not score_outputs._tlc_property_violated(0, real_temp_prop, "CommitMonotonicityProp")


def test_tlc_rejects_malformed_or_incomplete_results():
    progress = "@!@!@STARTMSG 2209:0 @!@!@\nProgress(-1) at 12:00\n@!@!@ENDMSG 2209 @!@!@\n"
    finish = "@!@!@STARTMSG 2186:0 @!@!@\nFinished in 10ms\n@!@!@ENDMSG 2186 @!@!@\n"
    assert score_outputs._tlc_clean_pass(0, progress + finish)
    assert not score_outputs._tlc_clean_pass(0, progress + finish, require_complete=True)
    for bad in (
        progress,
        finish,
        finish + progress,
        progress + finish.replace("ENDMSG 2186", "ENDMSG 1"),
        progress + finish + "@!@!@STARTMSG " + "9" * 5000 + ":1 @!@!@\n",
        progress + finish + "@!@!@STARTMSG 1000:1 @!@!@\n",
    ):
        assert not score_outputs._tlc_clean_pass(0, bad)


def test_cfg_requires_actual_invariants_and_properties():
    cfg = "INVARIANTS\n" + "\n".join(score_outputs.REQUIRED_TLA_SAFETY_INVS)
    cfg += "\nPROPERTIES\n" + "\n".join(score_outputs.REQUIRED_TLA_ACTION_PROPS)
    assert score_outputs._check_cfg_interface(cfg)[0]
    assert not score_outputs._check_cfg_interface(cfg.replace("LogMatching", '"LogMatching"'))[0]
    assert not score_outputs._check_cfg_interface(
        cfg.replace("LinearizableReadProp", "(* LinearizableReadProp *)")
    )[0]


def test_check_tla_interface_spec_syntax_variants():
    base_lines = [
        "---- MODULE LeaseRaftF_fixed ----",
        "VARIABLES " + ", ".join(score_outputs.REQUIRED_TLA_VARIABLES),
        "vars == <<term>>",
        "Init == TRUE",
        "Next == UNCHANGED vars",
    ]
    for act in score_outputs.REQUIRED_TLA_ACTIONS:
        base_lines.append(f"{act} == TRUE")
    for inv in score_outputs.REQUIRED_TLA_SAFETY_INVS:
        base_lines.append(f"{inv} == TRUE")
    for prop in score_outputs.REQUIRED_TLA_ACTION_PROPS:
        base_lines.append(f"{prop} == TRUE")
    prefix = "\n".join(base_lines) + "\n"

    valid_specs = [
        "Spec == Init /\\ [][Next]_vars",
        "Spec == (Init /\\ [][Next]_vars)",
        "Spec == ((Init) /\\ ([][Next]_vars))",
        "Spec == [][Next]_vars /\\ Init",
        "Spec ==\n    /\\ Init\n    /\\ [][Next]_vars",
        "Spec == (* comment *) (Init /\\ [][(Next)]_<<vars>>)",
        "Spec == Init /\\ [][Next]_vars /\\ WF_vars(Next)",
        "Spec\n  == Init /\\ []([Next]_vars)",
        r"Spec == Init \land [][Next]_vars",
        "Spec == " + "(" * 5000 + "Init /\\ [][Next]_vars" + ")" * 5000,
    ]
    for spec_def in valid_specs:
        ok, msg = score_outputs._check_tla_interface(prefix + spec_def + "\n====\n")
        assert ok, f"Expected valid Spec to pass ({spec_def!r}): {msg}"

    invalid_specs = [
        "Spec == Init /\\ [][UNCHANGED vars]_vars",
        "Spec == Init /\\ [][FALSE]_vars",
        "Spec == Init \\/ [][Next]_vars",
        r"Spec == Init \lor [][Next]_vars",
        "Spec == Init /\\ ([][Next]_vars \\/ FALSE)",
        "Spec == Init",
        "Spec == (Init /\\ [][Next]_otherVars)",
        "(* Spec == Init /\\ [][Next]_vars *)\nSpec == Init /\\ [][FALSE]_vars",
    ]
    for spec_def in invalid_specs:
        ok, _ = score_outputs._check_tla_interface(prefix + spec_def + "\n====\n")
        assert not ok, f"Expected invalid Spec to fail: {spec_def!r}"
