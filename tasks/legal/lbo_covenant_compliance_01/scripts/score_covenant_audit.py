"""Deterministic scorer for legal/lbo_covenant_compliance_01."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

CONTRACT_PATH = Path(__file__).resolve().parents[1] / "assets" / "input" / "output_contract.json"


def load_field_specs() -> dict[str, dict[str, Any]]:
    contract = json.loads(CONTRACT_PATH.read_text(encoding="utf-8"))
    return contract["fields"]


def score_submission(
    submission_payload: Any,
    answer_key: dict[str, float | bool],
    field_specs: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Score a parsed submission against the answer key using public field tolerances."""
    specs = field_specs if field_specs is not None else load_field_specs()
    if not isinstance(submission_payload, dict):
        return {"score": 0.0, "error": "submission root is not a JSON object", "fields": {}}

    total_weight = sum(float(spec["weight"]) for spec in specs.values())
    if total_weight <= 0:
        raise RuntimeError("output_contract.json defines non-positive total weight")

    earned = 0.0
    field_results: dict[str, Any] = {}
    for name, spec in specs.items():
        expected = answer_key[name]
        actual = submission_payload.get(name)
        expected_type = spec["type"]
        tolerance = float(spec["tolerance"])
        weight = float(spec["weight"])
        matched = False
        note = ""

        if name not in submission_payload:
            note = "missing field"
        elif expected_type == "boolean":
            if not isinstance(actual, bool):
                note = "expected a JSON boolean"
            else:
                matched = actual is expected
                if not matched:
                    note = "incorrect determination"
        elif expected_type == "number":
            if isinstance(actual, bool) or not isinstance(actual, (int, float)):
                note = "expected a JSON number"
            elif not math.isfinite(actual):
                note = "non-finite number"
            else:
                diff = abs(float(actual) - float(expected))
                matched = diff <= tolerance
                if not matched:
                    note = f"outside tolerance (abs diff {diff:.6f} > {tolerance})"
        else:
            raise RuntimeError(f"Unsupported field type {expected_type!r} for {name}")

        if matched:
            earned += weight
        field_results[name] = {
            "matched": matched,
            "weight": weight,
            "note": "accepted" if matched else note,
        }

    return {
        "score": round(earned / total_weight, 6),
        "earned_weight": earned,
        "total_weight": total_weight,
        "fields": field_results,
    }
