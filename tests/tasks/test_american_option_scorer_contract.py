from __future__ import annotations

import copy
import importlib.util
import io
import json
import sys
import warnings
from pathlib import Path

import numpy as np
import pytest

SCORER_PATH = (
    Path(__file__).resolve().parents[2]
    / "tasks/business_finance/american_option_pricing_ls/scripts/score_american_option_outputs.py"
)
SPEC = importlib.util.spec_from_file_location("american_option_scorer_contract_test", SCORER_PATH)
assert SPEC is not None and SPEC.loader is not None
SCORER = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = SCORER
SPEC.loader.exec_module(SCORER)

score_submission = SCORER.score_submission


def _to_npy(array: np.ndarray) -> bytes:
    buffer = io.BytesIO()
    np.save(buffer, array)
    return buffer.getvalue()


@pytest.fixture
def reference_results() -> dict:
    boundary = np.linspace(82.0, 108.0, 100)
    weights = [0.25, 0.20, 0.20, 0.15, 0.20]
    deltas = [-0.20, -0.21, -0.22, -0.20, -0.23]
    return {
        "tier1": {
            "S0": 100.0,
            "K": 100.0,
            "r": 0.05,
            "sigma": 0.2,
            "T": 1.0,
            "mc_n_paths": 100000,
            "bs_price": 10.4506,
            "bs_delta": 0.6368,
            "bs_gamma": 0.0188,
            "bs_vega": 37.524,
            "bs_theta": -6.414,
            "mc_price": 10.46,
            "mc_stderr": 0.06,
            "mc_within_2se": True,
        },
        "tier2": {
            "S0": 100.0,
            "K": 110.0,
            "r": 0.05,
            "sigma": 0.2,
            "T": 1.0,
            "n_paths": 100000,
            "n_steps": 100,
            "poly_degree": 3,
            "bs_european_put": 11.50,
            "american_put_price": 12.80,
            "american_put_se": 0.03,
            "european_mc_from_paths": 11.52,
            "early_exercise_premium": 1.28,
            "premium_positive": True,
            "bs_underestimates": True,
            "exercise_boundary_sample": [float(x) for x in boundary[::10]],
        },
        "tier3": {
            "n_assets": 5,
            "S0": [100.0] * 5,
            "sigma": [0.18, 0.22, 0.25, 0.20, 0.28],
            "weights": weights,
            "K": 95.0,
            "r": 0.05,
            "T": 1.0,
            "rho": 0.3,
            "n_paths": 200000,
            "n_steps": 100,
            "poly_degree": 3,
            "american_basket_put_price": 8.50,
            "american_basket_put_se": 0.02,
            "european_basket_put_mc": 7.10,
            "early_exercise_premium": 1.40,
            "deltas": deltas,
            "vegas": [15.0, 16.0, 17.0, 15.5, 18.0],
            "weighted_delta_sum": float(sum(w * 100.0 * d for w, d in zip(weights, deltas))),
        },
    }


@pytest.fixture
def reference_boundary() -> np.ndarray:
    return np.linspace(82.0, 108.0, 100)


@pytest.fixture
def reference_payloads(reference_results: dict, reference_boundary: np.ndarray) -> dict[str, bytes]:
    return {
        "results.json": json.dumps(reference_results).encode(),
        "exercise_boundary_tier2.npy": _to_npy(reference_boundary),
    }


def test_full_credit_submission_passes(reference_payloads: dict[str, bytes]):
    report = score_submission(reference_payloads, reference_payloads)
    assert report.score == 1.0
    assert report.tier1.passed and report.tier2.passed and report.tier3.passed


def test_truthful_tier1_tier2_without_tier3_scores_half(
    reference_results: dict, reference_payloads: dict[str, bytes]
):
    candidate = copy.deepcopy(reference_results)
    del candidate["tier3"]
    outputs = {
        "results.json": json.dumps(candidate).encode(),
        "exercise_boundary_tier2.npy": reference_payloads["exercise_boundary_tier2.npy"],
    }
    report = score_submission(outputs, reference_payloads)
    assert report.score == 0.5
    assert report.tier1.passed and report.tier2.passed and not report.tier3.passed


def test_all_nan_boundary_tail_fails_instead_of_bypassing_median_check(
    reference_results: dict, reference_boundary: np.ndarray, reference_payloads: dict[str, bytes]
):
    candidate_results = copy.deepcopy(reference_results)
    candidate_results["tier2"]["exercise_boundary_sample"][-1] = None
    candidate_boundary = reference_boundary.copy()
    candidate_boundary[-10:] = np.nan
    outputs = {
        "results.json": json.dumps(candidate_results).encode(),
        "exercise_boundary_tier2.npy": _to_npy(candidate_boundary),
    }
    with warnings.catch_warnings():
        warnings.simplefilter("error", RuntimeWarning)
        report = score_submission(outputs, reference_payloads)
    assert report.score == 0.0
    assert report.tier1.passed
    assert not report.tier2.passed
    assert "exercise boundary tail must contain finite entries" in report.tier2.reason


def test_boundary_with_sparse_early_nans_and_finite_tail_still_passes(
    reference_results: dict, reference_boundary: np.ndarray, reference_payloads: dict[str, bytes]
):
    candidate_results = copy.deepcopy(reference_results)
    candidate_results["tier2"]["exercise_boundary_sample"][0] = None
    candidate_boundary = reference_boundary.copy()
    candidate_boundary[0] = np.nan
    candidate_boundary[99] = np.nan
    outputs = {
        "results.json": json.dumps(candidate_results).encode(),
        "exercise_boundary_tier2.npy": _to_npy(candidate_boundary),
    }
    report = score_submission(outputs, reference_payloads)
    assert report.score == 1.0
    assert report.tier2.passed


def test_low_tail_median_still_fails(
    reference_results: dict, reference_boundary: np.ndarray, reference_payloads: dict[str, bytes]
):
    candidate_results = copy.deepcopy(reference_results)
    candidate_boundary = np.concatenate([np.linspace(80.0, 89.0, 90), np.full(10, 90.0)])
    candidate_results["tier2"]["exercise_boundary_sample"] = [
        float(x) for x in candidate_boundary[::10]
    ]
    outputs = {
        "results.json": json.dumps(candidate_results).encode(),
        "exercise_boundary_tier2.npy": _to_npy(candidate_boundary),
    }
    report = score_submission(outputs, reference_payloads)
    assert report.score == 0.0
    assert not report.tier2.passed
    assert "exercise boundary tail median must exceed 95" in report.tier2.reason


@pytest.mark.parametrize("raw_json", ["[1, 2, 3]", '"text"', "123", "null", "true"])
def test_non_object_json_root_returns_zero_without_raising(
    raw_json: str, reference_payloads: dict[str, bytes]
):
    outputs = {
        "results.json": raw_json.encode(),
        "exercise_boundary_tier2.npy": reference_payloads["exercise_boundary_tier2.npy"],
    }
    report = score_submission(outputs, reference_payloads)
    assert report.score == 0.0
    assert not report.results_json_valid
    assert not report.tier1.passed and not report.tier2.passed and not report.tier3.passed


@pytest.mark.parametrize("tier_name", ["tier1", "tier2", "tier3"])
@pytest.mark.parametrize("bad_tier", [None, [1, 2, 3], "invalid", 42])
def test_non_object_tier_sections_fail_cleanly(
    tier_name: str, bad_tier, reference_results: dict, reference_payloads: dict[str, bytes]
):
    candidate = copy.deepcopy(reference_results)
    candidate[tier_name] = bad_tier
    outputs = {
        "results.json": json.dumps(candidate).encode(),
        "exercise_boundary_tier2.npy": reference_payloads["exercise_boundary_tier2.npy"],
    }
    report = score_submission(outputs, reference_payloads)
    tier_report = getattr(report, tier_name)
    assert not tier_report.passed
    assert f"{tier_name} must be a JSON object" in tier_report.reason


def test_unreadable_boundary_and_invalid_json_do_not_crash(
    reference_results: dict, reference_payloads: dict[str, bytes]
):
    bad_json_outputs = {
        "results.json": b"{not json",
        "exercise_boundary_tier2.npy": reference_payloads["exercise_boundary_tier2.npy"],
    }
    report = score_submission(bad_json_outputs, reference_payloads)
    assert report.score == 0.0
    assert not report.results_json_valid

    bad_npy_outputs = {
        "results.json": json.dumps(reference_results).encode(),
        "exercise_boundary_tier2.npy": b"not a numpy file",
    }
    report = score_submission(bad_npy_outputs, reference_payloads)
    assert report.score == 0.0
    assert report.tier1.passed
    assert not report.tier2.passed


@pytest.mark.parametrize("missing_file", ["results.json", "exercise_boundary_tier2.npy"])
def test_missing_required_files_return_zero(
    missing_file: str, reference_payloads: dict[str, bytes]
):
    outputs = {key: value for key, value in reference_payloads.items() if key != missing_file}
    report = score_submission(outputs, reference_payloads)
    assert report.score == 0.0


def test_json_sample_mismatch_fails_tier2(
    reference_results: dict, reference_payloads: dict[str, bytes]
):
    candidate = copy.deepcopy(reference_results)
    candidate["tier2"]["exercise_boundary_sample"][3] += 0.5
    outputs = {
        "results.json": json.dumps(candidate).encode(),
        "exercise_boundary_tier2.npy": reference_payloads["exercise_boundary_tier2.npy"],
    }
    report = score_submission(outputs, reference_payloads)
    assert report.score == 0.0
    assert report.tier1.passed
    assert not report.tier2.passed
    assert "does not match exercise_boundary_tier2.npy" in report.tier2.reason


def test_wrong_boundary_shape_fails_tier2(reference_payloads: dict[str, bytes]):
    outputs = {
        "results.json": reference_payloads["results.json"],
        "exercise_boundary_tier2.npy": _to_npy(np.linspace(82.0, 108.0, 50)),
    }
    report = score_submission(outputs, reference_payloads)
    assert report.score == 0.0
    assert not report.tier2.passed
    assert "expected (100,)" in report.tier2.reason


def test_negative_standard_error_fails_tier1(
    reference_results: dict, reference_payloads: dict[str, bytes]
):
    candidate = copy.deepcopy(reference_results)
    candidate["tier1"]["mc_stderr"] = -0.06
    outputs = {
        "results.json": json.dumps(candidate).encode(),
        "exercise_boundary_tier2.npy": reference_payloads["exercise_boundary_tier2.npy"],
    }
    report = score_submission(outputs, reference_payloads)
    assert report.score == 0.0
    assert not report.tier1.passed


def test_collapsed_european_premium_fails_tier2(
    reference_results: dict, reference_payloads: dict[str, bytes]
):
    candidate = copy.deepcopy(reference_results)
    candidate["tier2"]["american_put_price"] = 11.52
    candidate["tier2"]["early_exercise_premium"] = 0.0
    outputs = {
        "results.json": json.dumps(candidate).encode(),
        "exercise_boundary_tier2.npy": reference_payloads["exercise_boundary_tier2.npy"],
    }
    report = score_submission(outputs, reference_payloads)
    assert report.score == 0.0
    assert not report.tier2.passed
