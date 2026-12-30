import json
import time
from pathlib import Path

from ale_verify import CheckResult, Verification

import score


GROUP_NAMES = {
    "floor": "floors_stairs",
    "edges": "wall_modules",
    "detail": "variants_landmarks",
    "props": "props",
}


def evaluate(output_directory, reference_directory, blender):
    truth, _ = score.load_reference(str(reference_directory))
    if not Path(blender).is_file():
        raise score.InfrastructureError(f"Blender executable not found: {blender}")
    deliverable = Path(output_directory) / "final.blend"
    extraction, error = score.extract(str(deliverable), str(reference_directory), str(blender), Path.cwd() / 'surface-evidence')
    if error:
        return {"score": 0.0, "error": error}
    result = score.score_level(extraction["pieces"], truth, extraction.get("obstacles"))
    for key in ("ignored_objects", "warnings", "surface_probes"):
        if key in extraction:
            result[key] = extraction[key]
    return result


def record_result(verification, result, elapsed):
    if result.get("infrastructure_error"):
        raise score.InfrastructureError(result.get("error", "evaluator failure"))
    accepted = bool(result.get("accepted", False))
    diagnostic = result.get("error") or "; ".join(result.get("rejected_by", [])) or "QA sign-off passed"
    for group, criterion in GROUP_NAMES.items():
        component = result.get("components", {}).get(group, {})
        value = component.get("f1", 0.0)
        verification.check(criterion, CheckResult(value, diagnostic, component), weight=score.WEIGHTS[group])
    verification.check(
        "route_fidelity",
        CheckResult(result.get("route_quality", 0.0), diagnostic, result.get("route", {})),
    )
    verification.check("level_reconstruction", CheckResult(result["score"], diagnostic, result))
    verification.stat("piece_match_raw", result.get("piece_score", 0.0))
    verification.stat("route_quality_raw", result.get("route_quality", 0.0))
    verification.stat("playable", float(result.get("playable", False)))
    verification.stat("sign_off_passed", float(accepted))
    verification.stat("verify_seconds", elapsed)
    verification.aggregate("overall", inputs=["level_reconstruction"])
    verification.write()


def main():
    started = time.monotonic()
    result = evaluate("/home/user/output", Path(__file__).parent / "assets/reference", "/usr/local/bin/blender")
    Path("evaluation-details.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    record_result(Verification(), result, time.monotonic() - started)


if __name__ == "__main__":
    main()
