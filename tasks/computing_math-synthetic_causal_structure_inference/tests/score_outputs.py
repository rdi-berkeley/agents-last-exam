"""Deterministic scorer for synthetic_causal_structure_inference.

v1.1's scripts/score_outputs.py with the same gates and weights (scenario 0.30, strategy 0.20,
identifiability 0.10, directed-edge F1 0.20, latent-pair F1 0.10, role accuracy 0.10, averaged
over the datasets). Changes:

- Where the two hidden families overlap, retain structural aliases but do not infer
  population mean effect identification from a potential instrument. Exclude strategy and
  identifiability from both the earned and available weight on those tables, independently
  of the submission. Tables still contribute equally to the final mean.
- Only an explicit [] can match an empty latent set. Unreadable latent fields get zero
  on that component; a non-list of directed edges or non-object of roles counts as empty.
- Both directions of a reciprocal edge count as predictions but neither as a directed hit.
  Undirected adjacency and cycles are diagnostics.
"""

from __future__ import annotations

from graphlib import CycleError, TopologicalSorter
from typing import Any

WEIGHTS = {"scenario": 0.30, "strategy": 0.20, "identifiable": 0.10, "edges": 0.20, "latent": 0.10, "roles": 0.10}
HIDDEN_FAMILIES = ("unobserved_confounder", "instrumental_variable")
INSTRUMENT_ROLES = {"covariate", "instrument"}


def zero_report(
    truth_map: dict[str, dict[str, Any]], *, schema_errors: list[str] | None = None
) -> dict[str, Any]:
    excluded = {identifier for identifier, truth in truth_map.items() if ambiguous_parents(truth)}
    assessed = len(truth_map) - len(excluded)
    dataset_results = [
        {
            "dataset_id": dataset_id,
            "scenario_correct": 0.0,
            "strategy_correct": None if dataset_id in excluded else 0.0,
            "identifiable_correct": None if dataset_id in excluded else 0.0,
            "edge_f1": 0.0,
            "latent_confounder_f1": 0.0,
            "role_accuracy": 0.0,
            "combined_score": 0.0,
        }
        for dataset_id in sorted(truth_map)
    ]
    aggregate = {
        "num_datasets": len(dataset_results),
        "scenario_accuracy": 0.0,
        "identification_scored_datasets": assessed,
        "strategy_accuracy": 0.0 if assessed else None,
        "identifiable_accuracy": 0.0 if assessed else None,
        "edge_f1_macro": 0.0,
        "latent_confounder_f1_macro": 0.0,
        "role_accuracy_macro": 0.0,
        "overall_score": 0.0,
    }
    if schema_errors:
        aggregate["schema_errors"] = schema_errors
    return {"aggregate": aggregate, "per_dataset": dataset_results}


def normalize_edge_list(edges: Any) -> set[tuple[str, str]]:
    if not isinstance(edges, list):
        return set()
    normalized: set[tuple[str, str]] = set()
    for edge in edges:
        if not isinstance(edge, list) or len(edge) != 2:
            continue
        normalized.add((str(edge[0]), str(edge[1])))
    return normalized


def readable_pairs(pairs: Any) -> bool:
    return isinstance(pairs, list) and all(
        isinstance(pair, list) and len(pair) == 2 and all(isinstance(node, str) for node in pair)
        for pair in pairs
    )


def unordered_pairs(edges: set[tuple[str, str]]) -> set[tuple[str, str]]:
    return {(min(source, target), max(source, target)) for source, target in edges}


def has_cycle(edges: set[tuple[str, str]]) -> bool:
    graph = TopologicalSorter()
    for source, target in edges:
        graph.add(target, source)
    try:
        graph.prepare()
    except CycleError:
        return True
    return False


def safe_div(numerator: float, denominator: float) -> float:
    if denominator == 0:
        return 0.0
    return numerator / denominator


def f1_from_sets(predicted: set[tuple[str, str]], truth: set[tuple[str, str]], *, directed: bool = False) -> float:
    if not predicted and not truth:
        return 1.0
    matches = predicted & truth
    if directed:
        matches = {(source, target) for source, target in matches if (target, source) not in predicted}
    true_positive = len(matches)
    precision = safe_div(true_positive, len(predicted))
    recall = safe_div(true_positive, len(truth))
    if precision + recall == 0:
        return 0.0
    return 2 * precision * recall / (precision + recall)


def role_accuracy(predicted_roles: dict[str, Any], truth_roles: dict[str, str], either: set[str]) -> float:
    """Share of the key's variables whose predicted role matches; a variable in `either` may be
    covariate or instrument."""
    if not truth_roles:
        return 1.0
    correct = 0
    for variable, truth_role in truth_roles.items():
        accepted = INSTRUMENT_ROLES if variable in either else {truth_role}
        role = predicted_roles.get(variable)
        if isinstance(role, str) and role in accepted:
            correct += 1
    return correct / len(truth_roles)


def ambiguous_parents(truth: dict[str, Any]) -> set[str]:
    """Locate the overlapping hidden-family motif, not proof of a valid instrument."""
    if truth["scenario"] not in HIDDEN_FAMILIES:
        return set()
    latent = unordered_pairs(normalize_edge_list(truth["latent_confounders"]))
    if ("T", "Y") not in latent:
        return set()
    edges = normalize_edge_list(truth.get("directed_edges"))
    in_latent = {node for pair in latent for node in pair}
    parents_t = {source for source, target in edges if target == "T"}
    parents_y = {source for source, target in edges if target == "Y"}
    return parents_t - parents_y - in_latent


def validate_submission_schema(
    submission: Any, reference: dict[str, Any]
) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]] | None, list[str]]:
    truth_map = {entry["dataset_id"]: entry for entry in reference.get("predictions", [])}
    errors: list[str] = []

    if not isinstance(submission, dict):
        return truth_map, None, ["submission root must be a JSON object"]

    expected_keys = {"benchmark_name", "predictions"}
    actual_keys = set(submission)
    if actual_keys != expected_keys:
        errors.append(
            "submission top-level keys must be exactly "
            f"{sorted(expected_keys)}; got {sorted(actual_keys)}"
        )

    expected_benchmark_name = reference.get("benchmark_name")
    benchmark_name = submission.get("benchmark_name")
    if not isinstance(benchmark_name, str):
        errors.append("benchmark_name must be a string")
    elif isinstance(expected_benchmark_name, str) and benchmark_name != expected_benchmark_name:
        errors.append(
            "benchmark_name must match the benchmark manifest/reference value "
            f"{expected_benchmark_name!r}"
        )

    predictions = submission.get("predictions")
    if not isinstance(predictions, list):
        errors.append("predictions must be a list")
        return truth_map, None, errors

    dataset_ids: list[str] = []
    for index, entry in enumerate(predictions):
        if not isinstance(entry, dict):
            errors.append(f"prediction at index {index} must be an object")
            continue
        dataset_id = entry.get("dataset_id")
        if not isinstance(dataset_id, str):
            errors.append(f"prediction at index {index} must include a string dataset_id")
            continue
        dataset_ids.append(dataset_id)

    if len(dataset_ids) != len(set(dataset_ids)):
        errors.append("predictions must not contain duplicate dataset_id values")

    truth_ids = set(truth_map)
    predicted_ids = set(dataset_ids)
    if predicted_ids != truth_ids:
        missing_ids = sorted(truth_ids - predicted_ids)
        extra_ids = sorted(predicted_ids - truth_ids)
        if missing_ids:
            errors.append(f"predictions missing dataset ids: {missing_ids}")
        if extra_ids:
            errors.append(f"predictions contain unknown dataset ids: {extra_ids}")

    return truth_map, predictions, errors


def evaluate_submission_json(submission: Any, reference: dict[str, Any]) -> dict[str, Any]:
    truth_map, prediction_entries, schema_errors = validate_submission_schema(submission, reference)
    if schema_errors:
        return zero_report(truth_map, schema_errors=schema_errors)

    assert prediction_entries is not None
    predictions = {entry["dataset_id"]: entry for entry in prediction_entries}

    dataset_results: list[dict[str, Any]] = []
    for dataset_id, truth in sorted(truth_map.items()):
        predicted = predictions[dataset_id]
        either = ambiguous_parents(truth)
        scenarios = HIDDEN_FAMILIES if either else (truth["scenario"],)
        scenario_correct = float(predicted.get("scenario") in scenarios)
        edges = normalize_edge_list(predicted.get("directed_edges"))
        truth_edges = normalize_edge_list(truth["directed_edges"])
        edge_f1 = f1_from_sets(edges, truth_edges, directed=True)
        adjacency_f1 = f1_from_sets(unordered_pairs(edges), unordered_pairs(truth_edges))
        latent = predicted.get("latent_confounders")
        latent_readable = readable_pairs(latent)
        if latent_readable:
            latent_f1 = f1_from_sets(
                unordered_pairs(normalize_edge_list(latent)),
                unordered_pairs(normalize_edge_list(truth["latent_confounders"])),
            )
        else:
            latent_f1 = 0.0
        roles = predicted.get("variable_roles", {})
        roles_score = role_accuracy(roles if isinstance(roles, dict) else {}, truth.get("variable_roles", {}), either)
        marks = {"scenario": scenario_correct, "edges": edge_f1, "latent": latent_f1, "roles": roles_score}
        if not either:
            marks["strategy"] = float(predicted.get("identification_strategy") == truth["identification_strategy"])
            marks["identifiable"] = float(predicted.get("identifiable_effect") == truth["identifiable_effect"])
        available_weight = sum(WEIGHTS[field] for field in marks)
        combined = sum(WEIGHTS[field] * mark for field, mark in marks.items()) / available_weight
        dataset_results.append(
            {
                "dataset_id": dataset_id,
                "scenario_correct": scenario_correct,
                "strategy_correct": marks.get("strategy"),
                "identifiable_correct": marks.get("identifiable"),
                "available_weight": available_weight,
                "edge_f1": edge_f1,
                "adjacency_f1": adjacency_f1,
                "has_directed_cycle": has_cycle(edges),
                "latent_field_readable": latent_readable,
                "latent_confounder_f1": latent_f1,
                "role_accuracy": roles_score,
                "combined_score": combined,
                "either_family_accepted": bool(either),
            }
        )

    n = len(dataset_results)
    assessed = [item for item in dataset_results if item["strategy_correct"] is not None]
    aggregate = {
        "num_datasets": n,
        "identification_scored_datasets": len(assessed),
        "scenario_accuracy": safe_div(sum(item["scenario_correct"] for item in dataset_results), n),
        "strategy_accuracy": sum(item["strategy_correct"] for item in assessed) / len(assessed) if assessed else None,
        "identifiable_accuracy": sum(item["identifiable_correct"] for item in assessed) / len(assessed) if assessed else None,
        "edge_f1_macro": safe_div(sum(item["edge_f1"] for item in dataset_results), n),
        "adjacency_f1_macro": safe_div(sum(item["adjacency_f1"] for item in dataset_results), n),
        "cyclic_datasets": sum(item["has_directed_cycle"] for item in dataset_results),
        "latent_confounder_f1_macro": safe_div(sum(item["latent_confounder_f1"] for item in dataset_results), n),
        "role_accuracy_macro": safe_div(sum(item["role_accuracy"] for item in dataset_results), n),
        "overall_score": min(1.0, max(0.0, safe_div(sum(item["combined_score"] for item in dataset_results), n))),
    }
    return {"aggregate": aggregate, "per_dataset": dataset_results}


def constant_guess_scores(reference: dict[str, Any]) -> dict[str, Any]:
    """Score the constant_guess calibration rule using only IDs and observed column names."""
    predictions = []
    for entry in reference["predictions"]:
        roles = dict.fromkeys(entry["variable_roles"], "covariate")
        roles.update(T="treatment", Y="outcome")
        predictions.append({
            "dataset_id": entry["dataset_id"],
            "scenario": "backdoor_criterion",
            "identification_strategy": "backdoor",
            "identifiable_effect": True,
            "variable_roles": roles,
            "directed_edges": [["T", "Y"]],
            "latent_confounders": [],
        })
    guess = {"benchmark_name": reference["benchmark_name"], "predictions": predictions}
    return evaluate_submission_json(guess, reference)["aggregate"]
