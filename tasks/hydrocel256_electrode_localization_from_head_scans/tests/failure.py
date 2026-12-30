import json
import os
from dataclasses import replace
from pathlib import Path
import tempfile

from ale_verify import VerificationRecord


def run_checked(operation):
    try:
        return operation()
    except Exception as exc:
        record_path = Path(os.environ["ALE_VERIFICATION_PATH"])
        previous = VerificationRecord()
        if record_path.exists():
            previous = VerificationRecord.from_dict(json.loads(record_path.read_text()))
        failure = str(exc) if str(exc).startswith("judge infrastructure:") else f"{type(exc).__name__}: {exc}"
        failure = failure[:2000]
        record = replace(previous, status="failed", failure=failure)
        with tempfile.NamedTemporaryFile(mode="w", dir=record_path.parent, delete=False) as stream:
            stream.write(record.to_json())
            temporary = stream.name
        os.replace(temporary, record_path)
        verdict = os.environ.get("ALE_VERDICT_PATH")
        if verdict:
            Path(verdict).unlink(missing_ok=True)
        raise
