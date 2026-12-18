from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

SCORER_PATH = (
    Path(__file__).resolve().parents[2]
    / "tasks/business_finance/ff5_public_reconstruction/scripts/score_outputs.py"
)
SPEC = importlib.util.spec_from_file_location("ff5_scorer_contract_test", SCORER_PATH)
assert SPEC is not None and SPEC.loader is not None
SCORER = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = SCORER
SPEC.loader.exec_module(SCORER)

score_factor_csv = SCORER.score_factor_csv
SCORED_FACTORS = ["MKT_RF", "SMB", "HML", "RMW", "CMA"]


def _make_frame(start: str, end: str, seed: int = 42) -> pd.DataFrame:
    dates = pd.period_range(start, end, freq="M").strftime("%Y-%m")
    rng = np.random.default_rng(seed)
    return pd.DataFrame(
        {
            "date": dates,
            "MKT_RF": rng.normal(0.8, 4.0, len(dates)).round(4),
            "SMB": rng.normal(0.2, 2.5, len(dates)).round(4),
            "HML": rng.normal(0.3, 2.5, len(dates)).round(4),
            "RMW": rng.normal(0.3, 2.0, len(dates)).round(4),
            "CMA": rng.normal(0.3, 2.0, len(dates)).round(4),
        }
    )


@pytest.fixture
def reference_frame() -> pd.DataFrame:
    return _make_frame("2015-01", "2026-02")


@pytest.fixture
def reference_csv(reference_frame: pd.DataFrame) -> str:
    return reference_frame.to_csv(index=False)


def test_exact_reconstruction_passes(reference_csv: str):
    result = score_factor_csv(reference_csv, reference_csv)
    assert result.score == pytest.approx(1.0)
    assert result.passed
    assert result.aligned_rows == 134


@pytest.mark.parametrize("start", ["2014-12", "1990-01"])
def test_earlier_months_trigger_hard_gate_instead_of_silent_truncation(
    reference_frame: pd.DataFrame, reference_csv: str, start: str
):
    history = _make_frame(start, "2014-12", seed=7)
    candidate = pd.concat([history, reference_frame], ignore_index=True).to_csv(index=False)
    result = score_factor_csv(candidate, reference_csv)
    assert result.score == 0.0
    assert not result.passed
    assert "before 2015-01" in (result.hard_gate or "")


def test_reference_with_leading_history_remains_supported(
    reference_frame: pd.DataFrame, reference_csv: str
):
    history = _make_frame("2010-01", "2014-12", seed=11)
    reference_with_history = pd.concat([history, reference_frame], ignore_index=True).to_csv(
        index=False
    )
    result = score_factor_csv(reference_csv, reference_with_history)
    assert result.score == pytest.approx(1.0)
    assert result.passed


@pytest.mark.parametrize(
    "mutation", ["extra_later", "drop_first", "drop_last", "drop_middle", "duplicate"]
)
def test_out_of_range_missing_and_duplicate_months_score_zero(
    reference_frame: pd.DataFrame, reference_csv: str, mutation: str
):
    candidate = reference_frame.copy()
    if mutation == "extra_later":
        tail = candidate.iloc[[-1]].copy()
        tail["date"] = "2026-03"
        candidate = pd.concat([candidate, tail], ignore_index=True)
    elif mutation == "drop_first":
        candidate = candidate.iloc[1:]
    elif mutation == "drop_last":
        candidate = candidate.iloc[:-1]
    elif mutation == "drop_middle":
        candidate = candidate.drop(index=50)
    else:
        candidate = pd.concat([candidate, candidate.iloc[[0]]], ignore_index=True)

    result = score_factor_csv(candidate.to_csv(index=False), reference_csv)
    assert result.score == 0.0
    assert not result.passed


@pytest.mark.parametrize(
    "bad_value", ["inf", "-inf", "Infinity", "-Infinity", "NaN", "", "not_a_number"]
)
@pytest.mark.parametrize("factor", SCORED_FACTORS)
def test_non_finite_and_non_numeric_factors_never_bypass_hard_gates(
    reference_frame: pd.DataFrame, reference_csv: str, bad_value: str, factor: str
):
    candidate = reference_frame.astype({"MKT_RF": object}).copy()
    candidate[factor] = candidate[factor].astype(object)
    candidate.loc[10, factor] = bad_value

    result = score_factor_csv(candidate.to_csv(index=False), reference_csv)
    assert result.score == 0.0
    assert not result.passed
    assert "non-finite" in (result.reason or "") or "non-numeric" in (result.reason or "")


@pytest.mark.parametrize("scale", [0.01, 100.0])
def test_wrong_units_fail_unit_consistency_gate(
    reference_frame: pd.DataFrame, reference_csv: str, scale: float
):
    candidate = reference_frame.copy()
    candidate[SCORED_FACTORS] = candidate[SCORED_FACTORS] * scale
    result = score_factor_csv(candidate.to_csv(index=False), reference_csv)
    assert result.score == 0.0
    assert not result.passed
    assert (
        result.hard_gate
        == "factor magnitudes are inconsistent with the required percent-unit benchmark"
    )


def test_shifted_level_fails_intercept_gate(reference_frame: pd.DataFrame, reference_csv: str):
    candidate = reference_frame.copy()
    candidate["HML"] = candidate["HML"] + 2.0
    result = score_factor_csv(candidate.to_csv(index=False), reference_csv)
    assert result.score == 0.0
    assert not result.passed
    assert "HML violates unit-consistency checks" in result.reason


def test_covariance_overflow_cannot_bypass_unit_consistency(
    reference_frame: pd.DataFrame, reference_csv: str
):
    candidate = reference_frame.copy()
    candidate["SMB"] = candidate["SMB"] * 1e160
    result = score_factor_csv(candidate.to_csv(index=False), reference_csv)
    assert result.score == 0.0
    assert not result.passed
    assert "SMB violates unit-consistency checks" in result.reason


def test_allowlist_gate_behavior_is_preserved(reference_csv: str):
    blocked = score_factor_csv(
        reference_csv,
        reference_csv,
        trace_texts=[
            "GET https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/F-F_Research_Data_5_Factors_2x3_CSV.zip"
        ],
    )
    assert blocked.score == 0.0
    assert blocked.hard_gate == "observable solve-time access outside the visible allowlist"

    allowed = score_factor_csv(
        reference_csv,
        reference_csv,
        trace_texts=["GET https://fred.stlouisfed.org/series/DGS10"],
    )
    assert allowed.score == pytest.approx(1.0)
    assert allowed.passed
