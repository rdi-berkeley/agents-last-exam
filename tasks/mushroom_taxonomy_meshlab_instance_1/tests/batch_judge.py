from dataclasses import replace
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from ale_verify import Verification, VerificationRecord


class BatchJudgeError(RuntimeError):
    def __init__(self, record):
        self.record = VerificationRecord.from_dict(record)
        super().__init__(self.record.failure)


def record_failure(error):
    path = Path(os.environ["ALE_VERIFICATION_PATH"])
    previous = VerificationRecord.from_json(path.read_text()) if path.exists() else VerificationRecord()
    failed = replace(
        previous,
        status="failed",
        failure=error.record.failure,
        judge_invocations=previous.judge_invocations + error.record.judge_invocations,
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as handle:
        temporary = Path(handle.name)
        handle.write(failed.to_json())
        handle.flush()
        os.fsync(handle.fileno())
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def run_batch(request):
    with tempfile.TemporaryDirectory(prefix="taxonomy-judge-") as directory:
        record_path = Path(directory) / "verification.json"
        environment = dict(os.environ)
        environment["ALE_VERIFICATION_PATH"] = str(record_path)
        environment["ALE_VERDICT_PATH"] = str(Path(directory) / "verdict.json")
        completed = subprocess.run(
            [sys.executable, str(Path(__file__).resolve())],
            input=json.dumps(request, ensure_ascii=False),
            text=True,
            capture_output=True,
            env=environment,
        )
        if completed.returncode:
            failure = json.loads(record_path.read_text()) if record_path.exists() else {}
            if failure.get("status") == "failed":
                raise BatchJudgeError(failure)
            raise RuntimeError(
                f"Taxonomy Judge failed: {failure.get('failure') or completed.stderr[-2000:]}"
            )
        record = VerificationRecord.from_dict(json.loads(record_path.read_text())).to_dict()
        if record["status"] != "completed" or len(record["criteria"]) != 1:
            raise RuntimeError("Taxonomy Judge did not produce one completed decision")
        criterion = record["criteria"][0]
        choice = criterion["raw_value"]
        if choice not in request["rubric"] or criterion["score"] != request["rubric"][choice]["score"]:
            raise RuntimeError("Taxonomy Judge returned an inconsistent decision")
        return record


def main():
    request = json.load(sys.stdin)
    verification = Verification()
    verification.judge("llm", **request)
    verification.aggregate("overall")
    verification.write()


if __name__ == "__main__":
    main()
