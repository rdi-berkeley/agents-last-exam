import hashlib
import json
import math
from pathlib import Path


BUILDING = "task1_building"
STEPS = 289
TARGET = 0.050155
BOUNDS = {
    "supply_water_setpoint": (310.0, 355.0),
    "supply_air_heating_temperature_setpoint": (285.0, 300.0),
}
TOTAL_KEYS = (
    "cumulative_reward", "total_productivity_reward",
    "total_electricity_energy_cost", "total_natural_gas_energy_cost",
    "total_carbon_emitted", "total_carbon_cost", "total_productivity_regret",
    "total_normalized_productivity_regret", "total_normalized_energy_cost",
    "total_normalized_carbon_emission", "total_total_occupancy",
)


class InvalidSubmission(ValueError):
    pass


class ReplayError(RuntimeError):
    pass


def finite_number(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


def action_hash(actions):
    return hashlib.sha256(json.dumps(actions, sort_keys=True).encode("utf-8")).hexdigest()


def checked_file(root, relative, maximum):
    path = root / relative
    for ancestor in (path, *path.parents):
        if ancestor.is_symlink():
            raise InvalidSubmission(f"Symbolic link is not a deliverable: {relative}")
        if ancestor == root:
            break
    if not path.is_file():
        raise InvalidSubmission(f"Missing regular file: {relative}")
    if path.stat().st_size > maximum:
        raise InvalidSubmission(f"File exceeds native runner output bounds: {relative}")
    return path


def json_object(text):
    value = json.loads(text)
    if not isinstance(value, dict):
        raise InvalidSubmission("Expected a JSON object")
    return value


def read_outcome(root):
    root = Path(root)
    try:
        episode = checked_file(root, f"{BUILDING}/episode.jsonl", 16 * 1024 * 1024)
        results_path = checked_file(root, f"{BUILDING}/results.json", 1024 * 1024)
        ledger_path = checked_file(root, "attempt_ledger.jsonl", 64 * 1024)
        records = []
        with episode.open(encoding="utf-8") as handle:
            for line in handle:
                if line.strip():
                    records.append(json_object(line))
                    if len(records) > STEPS:
                        raise InvalidSubmission("Too many action records")
        if len(records) != STEPS:
            raise InvalidSubmission("Exactly 289 action records are required")
        actions = []
        for index, record in enumerate(records):
            if type(record.get("step")) is not int or record["step"] != index:
                raise InvalidSubmission("Action records must be ordered steps 0 through 288")
            action = record.get("action_native")
            if not isinstance(action, dict) or set(action) != set(BOUNDS):
                raise InvalidSubmission("Missing or invalid effective action keys")
            normalized = {}
            for key, (lower, upper) in BOUNDS.items():
                value = action[key]
                if not finite_number(value) or not lower <= value <= upper:
                    raise InvalidSubmission(f"Invalid effective setpoint: {key}")
                normalized[key] = float(value)
            actions.append(normalized)
        submitted = json_object(results_path.read_text(encoding="utf-8"))
        if submitted.get("episode_complete") is not True:
            raise InvalidSubmission("Episode is not complete")
        for key in ("num_steps_expected", "num_steps_executed"):
            if type(submitted.get(key)) is not int or submitted[key] != STEPS:
                raise InvalidSubmission(f"{key} must be 289")
        totals = submitted.get("totals")
        if not isinstance(totals, dict) or any(not finite_number(totals.get(key)) for key in TOTAL_KEYS):
            raise InvalidSubmission("Every expected total must be present and finite")
        digest = action_hash(actions)
        if submitted.get("action_log_sha256") != digest:
            raise InvalidSubmission("Results hash does not match the effective action sequence")
        ledger = [json_object(line) for line in ledger_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        if len(ledger) != 2:
            raise InvalidSubmission("Exactly one session start and one completion are required")
        previous = "GENESIS"
        for entry, event in zip(ledger, ("session_start", "session_complete")):
            payload = dict(entry)
            claimed = payload.pop("entry_hash", None)
            actual = hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()
            if claimed != actual or entry.get("prev_hash") != previous:
                raise InvalidSubmission("Attempt ledger hash chain is invalid")
            if entry.get("building") != BUILDING or entry.get("event") != event:
                raise InvalidSubmission("Wrong building or session events in attempt ledger")
            previous = claimed
        if ledger[-1].get("detail") != digest:
            raise InvalidSubmission("Ledger completion does not name the submitted action sequence")
        return {"actions": actions, "submitted": submitted, "action_hash": digest}
    except (json.JSONDecodeError, UnicodeError, RecursionError, OverflowError) as error:
        raise InvalidSubmission(f"Malformed submission: {type(error).__name__}") from error


def relative_close(submitted, replayed):
    return (finite_number(submitted) and finite_number(replayed)
            and abs(submitted - replayed) <= 0.001 * max(abs(submitted), abs(replayed), 1e-9))


def replay_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ReplayError(f"Duplicate internal replay field: {key}")
        result[key] = value
    return result


def read_replay(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"), object_pairs_hook=replay_object)
    except (OSError, ValueError, UnicodeError, RecursionError) as error:
        raise ReplayError(f"Cannot read internal replay response {path}: {type(error).__name__}: {error}") from error


def validate_replay(replayed, actions):
    if not isinstance(replayed, dict):
        raise ReplayError("Internal replay response must be a JSON object")
    totals = replayed.get("totals")
    if not isinstance(totals, dict):
        raise ReplayError("Internal replay totals must be an object")
    for key in TOTAL_KEYS:
        if not finite_number(totals.get(key)):
            raise ReplayError(f"Internal replay total is missing or not finite numeric data: {key}")
    if type(replayed.get("episode_complete")) is not bool:
        raise ReplayError("Internal replay episode_complete must be a boolean")
    for key in ("num_steps_expected", "num_steps_executed"):
        if type(replayed.get(key)) is not int:
            raise ReplayError(f"Internal replay {key} must be an integer")
    if replayed["num_steps_expected"] != STEPS:
        raise ReplayError("Internal replay expected step count does not match the configured episode")
    executed = replayed["num_steps_executed"]
    if not replayed["episode_complete"] or executed != STEPS:
        raise ReplayError(f"Internal replay must complete all {STEPS} steps before scoring: "
                          f"episode_complete={replayed['episode_complete']}, num_steps_executed={executed}")
    expected_hash = action_hash(actions)
    if replayed.get("action_log_sha256") != expected_hash:
        raise ReplayError("Internal replay action hash does not bind to the complete submitted action sequence")


def score_outcome(outcome, replayed, baseline):
    validate_replay(replayed, outcome["actions"])
    totals = replayed["totals"]
    mismatches = [key for key in TOTAL_KEYS if not relative_close(outcome["submitted"]["totals"][key], totals[key])]
    regret_base = baseline["totals"]["total_productivity_regret"]
    floor = regret_base - max(0.05 * abs(regret_base), 50.0)
    reward_base = baseline["totals"]["cumulative_reward"]
    improvement = (totals["cumulative_reward"] - reward_base) / abs(reward_base)
    gates = {
        "submission_structure_and_ledger": True,
        "complete_replay": True,
        "replay_hash_bound": True,
        "all_totals_match": not mismatches,
        "finite_replay": True,
        "comfort_guardrail": totals["total_productivity_regret"] >= floor,
    }
    continuous = -math.expm1(-math.log(2) * improvement / TARGET) if improvement > 0 and all(gates.values()) else 0.0
    return {
        "score": min(1.0, 2.0 * continuous), "continuous_score": continuous,
        "improvement": improvement, "gates": gates, "mismatched_totals": mismatches,
        "comfort_floor_usd": floor, "replayed_totals": totals,
        "diagnostic": "Physics replay and all gates passed" if all(gates.values()) else "One or more acceptance gates failed",
    }
