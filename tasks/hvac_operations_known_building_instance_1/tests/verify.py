import json
from pathlib import Path
import subprocess
import time

from logic import InvalidSubmission, ReplayError, read_outcome, read_replay, score_outcome


def evaluate_replay(outcome, baseline, stage, replay_seconds):
    try:
        replayed = read_replay(stage / "replay/results.json")
        return score_outcome(outcome, replayed, baseline)
    except ReplayError as error:
        (stage / "replay-error.json").write_text(json.dumps({
            "error": str(error), "response": "replay/results.json",
            "action_hash": outcome["action_hash"], "replay_seconds": replay_seconds,
        }, indent=2))
        raise


def main():
    from ale_verify import CheckResult, Verification

    verification = Verification()
    started = time.monotonic()
    replay_seconds = 0.0
    try:
        outcome = read_outcome("/home/hvac/submission")
    except InvalidSubmission as error:
        details = {"score": 0.0, "continuous_score": 0.0,
                   "gates": {"submission_structure_and_ledger": False},
                   "diagnostic": str(error)}
    else:
        baseline = json.loads(Path("assets/baseline.json").read_text())
        stage = Path.cwd()
        actions_path = stage / "replay-actions.jsonl"
        actions_path.write_text("".join(json.dumps({"action_native": action}) + "\n" for action in outcome["actions"]))
        replay_started = time.monotonic()
        with (stage / "replay.log").open("w") as log:
            result = subprocess.run(
                ["/opt/hvac-venv/bin/python", "-I", str(stage / "replay_worker.py"),
                 "--actions", str(actions_path),
                 "--config", str(stage / "assets/task1_building.gin"),
                 "--output", str(stage / "replay")],
                stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                timeout=8000, check=False,
            )
        replay_seconds = time.monotonic() - replay_started
        if result.returncode:
            raise RuntimeError(f"Physics replay failed (exit {result.returncode}); see replay.log: "
                               + (stage / "replay.log").read_text()[-6000:])
        details = evaluate_replay(outcome, baseline, stage, replay_seconds)
    details["verify_seconds"] = time.monotonic() - started
    Path("check-details.json").write_text(json.dumps(details, indent=2, allow_nan=False))
    verification.check("operating_performance", CheckResult(
        score=details["score"], diagnostic=details["diagnostic"], raw_value=details,
    ))
    verification.stat("continuous_performance", details["continuous_score"])
    verification.stat("replay_seconds", replay_seconds)
    verification.stat("verify_seconds", details["verify_seconds"])
    verification.aggregate("overall", inputs=["operating_performance"])
    verification.write()


if __name__ == "__main__":
    main()
