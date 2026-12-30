from pathlib import Path
import json
import time

from ale_verify import CheckResult, Verification
from midi_score import evaluate_track


def main():
    started = time.monotonic()
    expected = json.loads(Path("assets/expected.json").read_text())["tracks"]
    verification = Verification()
    for track_id, spec in sorted(expected.items()):
        result = evaluate_track(track_id, spec, Path("/home/user/output"), Path("assets/ground_truth"))
        verification.check(track_id, CheckResult(
            score=result["score"],
            diagnostic="Every part passes" if result["passed"] else result.get("rejected", "One or more parts fail"),
            raw_value=result,
        ))
    verification.stat("elapsed_seconds", time.monotonic() - started)
    verification.aggregate("overall")
    verification.write()


if __name__ == "__main__":
    main()
