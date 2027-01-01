from __future__ import annotations

import copy
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from ale_run.tasks.loader import TaskLoader
from tasks.legal.lbo_covenant_compliance_01 import main
from tasks.legal.lbo_covenant_compliance_01.scripts.reference_solution import compute_reference
from tasks.legal.lbo_covenant_compliance_01.scripts.score_covenant_audit import (
    load_field_specs,
    score_submission,
)

ROOT = Path(__file__).resolve().parents[2]
TASK_DIR = ROOT / "tasks" / "legal" / "lbo_covenant_compliance_01"

EXPECTED_ANSWERS = {
    "restructuring_addback_allowed_usd": 19764705.88,
    "consolidated_ebitda_usd": 147164705.88,
    "senior_secured_net_debt_usd": 418000000.00,
    "total_net_debt_usd": 557500000.00,
    "senior_secured_net_leverage_x": 2.8404,
    "total_net_leverage_x": 3.7883,
    "maintenance_covenant_tested": True,
    "maintenance_covenant_compliant": True,
    "excess_cash_flow_usd": 84164705.88,
    "ecf_sweep_pct": 25.0,
    "ecf_prepayment_required_usd": 5041176.47,
    "proposed_dividend_permitted": False,
    "max_dividend_capacity_usd": 8500000.00,
    "proposed_equipment_debt_permitted": False,
    "max_new_secured_debt_usd": 20777647.06,
}


def _make_fake_session(initial_files: dict[str, bytes] | None = None):
    files = dict(initial_files or {})
    directories: set[str] = set()

    async def run_command(cmd: str, check: bool = True):
        for part in cmd.split(" && "):
            tokens = part.split()
            if tokens[:2] == ["mkdir", "-p"]:
                directories.update(tokens[2:])
            elif tokens[:2] == ["rm", "-rf"]:
                for target in tokens[2:]:
                    files.pop(target, None)
                    directories.discard(target)
        return {"stdout": "", "stderr": "", "returncode": 0}

    async def write_file(path: str, content: str):
        files[path] = content.encode("utf-8")

    session = SimpleNamespace(
        run_command=AsyncMock(side_effect=run_command),
        write_file=AsyncMock(side_effect=write_file),
        read_bytes=AsyncMock(side_effect=lambda path: files[path]),
        file_exists=AsyncMock(side_effect=lambda path: path in files),
        directory_exists=AsyncMock(side_effect=lambda path: path in directories),
    )
    return session, files, directories


@pytest.fixture
def task_meta() -> dict:
    return main.LboCovenantComplianceConfig().to_metadata()


@pytest.fixture
def answers() -> dict:
    computed, _ = compute_reference()
    return computed


def test_reference_model_matches_hand_computed_ground_truth(answers):
    assert answers == EXPECTED_ANSWERS


def test_reference_audit_trail_and_circular_cap_identity():
    _, details = compute_reference()
    pre_proforma = float(details["pre_proforma_ebitda"])
    allowed_restructuring = EXPECTED_ANSWERS["restructuring_addback_allowed_usd"]
    assert allowed_restructuring / pre_proforma == pytest.approx(0.15, abs=1e-9)
    assert float(details["portside_pre_acquisition_ebitda"]) == pytest.approx(10600000.0)
    assert float(details["allowed_synergies"]) == pytest.approx(4800000.0)
    assert float(details["builder_gross_capacity"]) == pytest.approx(36500000.0)
    assert float(details["builder_usable"]) == 0.0


def test_public_contract_covers_exact_reference_fields_and_unit_weights(answers):
    specs = load_field_specs()
    assert set(specs) == set(EXPECTED_ANSWERS)
    assert sum(spec["weight"] for spec in specs.values()) == 100
    for name, spec in specs.items():
        assert spec["type"] == ("boolean" if isinstance(answers[name], bool) else "number")


def test_task_loader_discovers_self_contained_linux_task():
    loader = TaskLoader(str(TASK_DIR))
    loaded = loader.load()
    assert loaded["task_data"].requires_task_data is False
    assert loaded["os_type"] == "linux"
    assert loaded["image_category"] == "cpu-free-ubuntu"
    assert callable(loader.get_setup_fn())
    assert callable(loader.get_evaluate_fn())
    card = json.loads((TASK_DIR / "task_card.json").read_text(encoding="utf-8"))
    assert card["taskId"] == "legal/lbo_covenant_compliance_01"
    assert card["category"] == "legal"


async def test_start_stages_only_public_inputs_and_hides_reference(task_meta):
    session, files, directories = _make_fake_session()
    await main.start(SimpleNamespace(metadata=task_meta), session)

    staged_names = {
        path.removeprefix(f"{task_meta['input_dir']}/")
        for path in files
        if path.startswith(f"{task_meta['input_dir']}/")
    }
    asset_names = {p.name for p in (TASK_DIR / "assets" / "input").iterdir() if p.is_file()}
    assert staged_names == asset_names
    assert len(staged_names) == 9
    assert not any("reference" in path for path in files)
    assert task_meta["reference_dir"] not in directories


async def test_start_cleans_stale_reference_dir_from_reused_vm(task_meta):
    session, files, directories = _make_fake_session()
    directories.add(task_meta["reference_dir"])
    files[task_meta["output_file"]] = b"stale"
    await main.start(SimpleNamespace(metadata=task_meta), session)
    assert task_meta["reference_dir"] not in directories
    assert task_meta["output_file"] not in files


async def test_start_raises_if_reference_dir_cannot_be_removed(task_meta):
    session, _, _ = _make_fake_session()
    session.directory_exists = AsyncMock(
        side_effect=lambda path: path == task_meta["reference_dir"]
    )
    with pytest.raises(RuntimeError, match="reference directory must stay hidden"):
        await main.start(SimpleNamespace(metadata=task_meta), session)


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig"])
async def test_full_workflow_perfect_submission_scores_one(task_meta, answers, encoding):
    session, files, _ = _make_fake_session()
    await main.start(SimpleNamespace(metadata=task_meta), session)
    files[task_meta["output_file"]] = json.dumps(answers).encode(encoding)

    scores = await main.evaluate(SimpleNamespace(metadata=task_meta), session)
    assert scores == [1.0]


def test_unrounded_full_precision_submission_also_scores_one(answers):
    unrounded = dict(answers)
    unrounded["consolidated_ebitda_usd"] = 147164705.88235294
    unrounded["restructuring_addback_allowed_usd"] = 19764705.88235294
    unrounded["ecf_prepayment_required_usd"] = 5041176.470588235
    assert score_submission(unrounded, answers)["score"] == 1.0


@pytest.mark.parametrize(
    "raw_output",
    [b"", b"{broken", b"```json\n{}\n```", b"\xff\xfe\x00", b"[1, 2]", b"null", b'{"a": 1,}'],
)
async def test_malformed_or_non_object_output_scores_zero(task_meta, raw_output):
    session, files, _ = _make_fake_session()
    files[task_meta["output_file"]] = raw_output
    assert await main.evaluate(SimpleNamespace(metadata=task_meta), session) == [0.0]


async def test_missing_output_and_empty_object_score_zero(task_meta):
    session, files, directories = _make_fake_session()
    assert await main.evaluate(SimpleNamespace(metadata=task_meta), session) == [0.0]

    files[task_meta["output_file"]] = b"{}"
    assert await main.evaluate(SimpleNamespace(metadata=task_meta), session) == [0.0]

    del files[task_meta["output_file"]]
    directories.add(task_meta["output_file"])
    assert await main.evaluate(SimpleNamespace(metadata=task_meta), session) == [0.0]


def _rescale_ebitda_dependent_fields(candidate: dict, ebitda: float) -> None:
    candidate["consolidated_ebitda_usd"] = ebitda
    ssnlr = candidate["senior_secured_net_debt_usd"] / ebitda
    tnlr = candidate["total_net_debt_usd"] / ebitda
    candidate["senior_secured_net_leverage_x"] = round(ssnlr, 4)
    candidate["total_net_leverage_x"] = round(tnlr, 4)
    ecf = ebitda - 35000000 - 4600000 - 19400000 - 4000000
    candidate["excess_cash_flow_usd"] = round(ecf, 2)
    sweep = 50.0 if ssnlr > 3.50 else (25.0 if ssnlr > 2.75 else 0.0)
    candidate["ecf_sweep_pct"] = sweep
    candidate["ecf_prepayment_required_usd"] = round(max(0.0, sweep / 100 * ecf - 16000000), 2)
    builder_open = tnlr <= 3.50
    max_div = (36500000.0 if builder_open else 0.0) + 8500000.0
    candidate["max_dividend_capacity_usd"] = max_div
    candidate["proposed_dividend_permitted"] = 28000000.0 <= max_div
    max_debt = max(0.0, 2.90 * ebitda - candidate["senior_secured_net_debt_usd"]) + 12000000.0
    candidate["max_new_secured_debt_usd"] = round(max_debt, 2)
    candidate["proposed_equipment_debt_permitted"] = 22000000.0 <= max_debt


def test_management_adjusted_ebitda_shortcut_fails_multiple_checks(answers):
    candidate = copy.deepcopy(answers)
    _rescale_ebitda_dependent_fields(candidate, 168600000.0)
    result = score_submission(candidate, answers)
    assert 0.0 < result["score"] <= 0.40
    assert result["fields"]["consolidated_ebitda_usd"]["matched"] is False
    assert result["fields"]["ecf_sweep_pct"]["matched"] is False
    assert result["fields"]["proposed_dividend_permitted"]["matched"] is False
    assert result["fields"]["proposed_equipment_debt_permitted"]["matched"] is False


def test_uncapped_restructuring_addback_flips_sweep_tier(answers):
    candidate = copy.deepcopy(answers)
    candidate["restructuring_addback_allowed_usd"] = 26000000.0
    _rescale_ebitda_dependent_fields(candidate, 108000000 + 4000000 + 26000000 + 10600000 + 4800000)
    candidate["restructuring_addback_allowed_usd"] = 26000000.0
    result = score_submission(candidate, answers)
    assert result["score"] < 0.75
    assert result["fields"]["consolidated_ebitda_usd"]["matched"] is False
    assert result["fields"]["ecf_sweep_pct"]["matched"] is False
    assert result["fields"]["ecf_prepayment_required_usd"]["matched"] is False


def test_pre_effect_cap_misreading_loses_ebitda_and_ecf_credit(answers):
    candidate = copy.deepcopy(answers)
    _rescale_ebitda_dependent_fields(candidate, 112000000 + 16800000 + 10600000 + 4800000)
    candidate["restructuring_addback_allowed_usd"] = 16800000.0
    result = score_submission(candidate, answers)
    assert result["score"] < 0.80
    assert result["fields"]["restructuring_addback_allowed_usd"]["matched"] is False
    assert result["fields"]["consolidated_ebitda_usd"]["matched"] is False


def test_netting_all_cash_flips_sweep_tier(answers):
    candidate = copy.deepcopy(answers)
    candidate["senior_secured_net_debt_usd"] = 448000000.0 - 49600000.0
    candidate["total_net_debt_usd"] = 587500000.0 - 49600000.0
    _rescale_ebitda_dependent_fields(candidate, answers["consolidated_ebitda_usd"])
    candidate["consolidated_ebitda_usd"] = answers["consolidated_ebitda_usd"]
    result = score_submission(candidate, answers)
    assert result["fields"]["senior_secured_net_debt_usd"]["matched"] is False
    assert result["fields"]["ecf_sweep_pct"]["matched"] is False
    assert result["score"] < 0.80


def test_ignoring_builder_basket_leverage_proviso_overstates_dividend(answers):
    candidate = copy.deepcopy(answers)
    candidate["proposed_dividend_permitted"] = True
    candidate["max_dividend_capacity_usd"] = 36500000.0 + 8500000.0
    result = score_submission(candidate, answers)
    assert result["fields"]["proposed_dividend_permitted"]["matched"] is False
    assert result["fields"]["max_dividend_capacity_usd"]["matched"] is False
    assert result["score"] == pytest.approx(0.90)


def test_netting_new_debt_proceeds_wrongly_approves_facility(answers):
    candidate = copy.deepcopy(answers)
    candidate["proposed_equipment_debt_permitted"] = True
    candidate["max_new_secured_debt_usd"] = 22000000.0
    result = score_submission(candidate, answers)
    assert result["fields"]["proposed_equipment_debt_permitted"]["matched"] is False
    assert result["fields"]["max_new_secured_debt_usd"]["matched"] is False
    assert result["score"] == pytest.approx(0.88)


def test_non_finite_and_wrong_typed_values_do_not_earn_credit_or_crash(answers):
    candidate = copy.deepcopy(answers)
    candidate["consolidated_ebitda_usd"] = float("nan")
    candidate["excess_cash_flow_usd"] = float("inf")
    candidate["senior_secured_net_debt_usd"] = True
    candidate["maintenance_covenant_tested"] = "true"
    candidate["total_net_debt_usd"] = "557500000.00"
    result = score_submission(candidate, answers)
    for field in (
        "consolidated_ebitda_usd",
        "excess_cash_flow_usd",
        "senior_secured_net_debt_usd",
        "maintenance_covenant_tested",
        "total_net_debt_usd",
    ):
        assert result["fields"][field]["matched"] is False
    assert result["score"] == pytest.approx(1.0 - (10 + 8 + 6 + 4 + 6) / 100)


def test_numeric_tolerance_boundaries(answers):
    specs = load_field_specs()
    for name in ("consolidated_ebitda_usd", "senior_secured_net_leverage_x", "ecf_sweep_pct"):
        tol = specs[name]["tolerance"]
        inside = dict(answers)
        inside[name] = answers[name] + tol * 0.99
        assert score_submission(inside, answers)["fields"][name]["matched"] is True

        outside = dict(answers)
        outside[name] = answers[name] + tol * 1.01
        assert score_submission(outside, answers)["fields"][name]["matched"] is False
