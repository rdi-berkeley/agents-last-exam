import json
from pathlib import Path
import time

from ale_verify import CheckResult, Verification
from scoring import score_submission


def main():
    started = time.monotonic()
    result = score_submission("/home/user/output")
    result["elapsed_seconds"] = time.monotonic() - started
    Path("metric-details.json").write_text(json.dumps(result, indent=2))
    verification = Verification()
    for key in ("tracking", "mitosis"):
        detail = result.get("error", json.dumps(result, sort_keys=True))
        verification.check(key, CheckResult(result[key], detail, result.get(
            "hota" if key == "tracking" else "division_f1")), weight=1.0)
    verification.stat("format_valid", float(result["format_valid"]))
    verification.stat("elapsed_seconds", result["elapsed_seconds"])
    for key in ("hota", "division_f1", "division_tp", "division_fp", "division_fn", "detection_rows",
                "detection_iou", "detection_tp", "detection_fp", "detection_fn", "detection_precision",
                "division_matched_daughters", "division_extra_daughters", "division_daughter_precision"):
        if key in result:
            verification.stat(key, result[key])
    verification.aggregate("overall", inputs=["tracking", "mitosis"])
    verification.write()


if __name__ == "__main__":
    main()
