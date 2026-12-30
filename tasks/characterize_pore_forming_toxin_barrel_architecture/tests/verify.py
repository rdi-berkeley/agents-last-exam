import json
from pathlib import Path
from time import monotonic

from ale_verify import Verification

from answer import evaluate_answer


def verify_submission(answer_path: Path, reference_path: Path) -> None:
    started = monotonic()
    reference = json.loads(reference_path.read_text(encoding="utf-8"))
    results = evaluate_answer(answer_path, reference)
    verification = Verification()
    for name, result in results.items():
        verification.check(name, result)
    verification.aggregate("overall")
    verification.stat("evaluation_seconds", monotonic() - started)
    verification.write()


if __name__ == "__main__":
    verify_submission(
        Path("/home/user/output/answer.txt"),
        Path(__file__).parent / "assets/reference.json",
    )
