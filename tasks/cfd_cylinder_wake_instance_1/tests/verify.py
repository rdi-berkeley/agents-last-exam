import json
import os
from pathlib import Path
import time

from ale_verify import CheckResult, Verification
from cwb_eval.common import Report
from cwb_eval.evaluate import build_library, check_openfoam
from cwb_eval import s1, s2, s3
from scoring import WEIGHTS, documentation_evidence, safe_record, supporting_evidence, time_score
from results_summary import assess_overall_delivery
from documentation import assess_documentation
from starter import assess_starter, completion_gates
from version_metadata import assess_versions


def main():
    started = time.monotonic()
    output = Path("/home/user/output")
    private = Path("assets/private").resolve()
    work = Path("/var/lib/cwb-verification")
    work.mkdir(parents=True, exist_ok=True)
    clock = json.loads(Path("/var/lib/cwb-timing/clock.json").read_text())
    elapsed = float(clock["elapsed_s"])
    time_score(0, elapsed)
    differences = check_openfoam(private)
    if differences:
        raise RuntimeError(f"Pinned OpenFOAM installation differs from the supplied manifest: {differences}")
    os.environ["CWB_LIBDIR"] = build_library(work)
    from cwbench.foam import foam_env
    foam_env.cache_clear()
    protocol = json.loads((private / "protocol.json").read_text())
    report = Report()
    timings, stage_results = {}, {}
    for stage, operation in (
        ("stage1", lambda: s1.score(output, work, protocol, report)),
        ("stage2", lambda: s2.score(output, work, private, protocol, report)),
        ("stage3", lambda: s3.score(output, work, private, protocol, report, jobs=7)),
    ):
        stage_start = time.monotonic()
        stage_results[stage] = operation()
        timings[stage] = time.monotonic() - stage_start
    present = {item["item"] for item in report.items}
    if present != set(WEIGHTS):
        raise RuntimeError(f"Incomplete scoring record: missing={set(WEIGHTS)-present}, extra={present-set(WEIGHTS)}")
    checks, delivery, hash_selection = supporting_evidence(output, stage_results["stage1"], stage_results["stage3"])
    verification = Verification()
    checks["overall"]["versions"] = assess_versions(verification, output, work) == 1.0
    delivery["overall"] = assess_overall_delivery(verification, output, work, checks["overall"])
    implementation, implementation_details = assess_starter(Path("/home/user/input"), work, verification)
    for stage, score in implementation.items():
        verification.check(f"implementation.{stage}", CheckResult(
            score, "Required starter functions and protected final state", implementation_details))
    evidence = documentation_evidence(output, report.items, checks)
    documentation = assess_documentation(verification, output, work, evidence)
    for name, score in delivery.items():
        if name != "overall":
            verification.check(f"delivery.{name}", CheckResult(score, "Required supporting evidence", checks[name]))
    gates = completion_gates(delivery, documentation, implementation)
    for item in report.items:
        score = item["points"] / item["max"] * gates.get(item["item"], 1.0)
        verification.check(item["item"], CheckResult(score, item["detail"], safe_record(item)), weight=WEIGHTS[item["item"]])
    plan = verification.aggregate("plan", inputs=list(WEIGHTS))
    final, minutes = time_score(100 * plan, elapsed)
    verification.stat("solver_elapsed_seconds", elapsed)
    verification.stat("full_minutes", minutes)
    verification.stat("penalty_points", 1.5 * minutes)
    verification.stat("verify_seconds", time.monotonic() - started)
    for stage, duration in timings.items():
        verification.stat(f"{stage}_seconds", duration)
    verification.check("time_adjusted", CheckResult(final, "Public full-minute time penalty",
                                                   {"evaluation_flags": safe_record(report.flags)}))
    verification.aggregate("overall", inputs=["time_adjusted"])
    (work / "evaluation-details.json").write_text(json.dumps(safe_record({
        "items": report.items, "flags": report.flags, "timings": timings,
        "delivery": checks, "hash_selection": hash_selection,
        "evidence_bytes": len(evidence.encode()), "implementation": implementation_details,
    }), indent=2, allow_nan=False))
    verification.write()


if __name__ == "__main__":
    main()
