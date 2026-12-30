from pathlib import Path

from ale_verify import CheckResult, Verification

from audit import Reference, WEIGHTS, evaluate


def verify_output(output, inputs, assets):
    reference = Reference(assets)
    result = evaluate(output, inputs, reference)
    verification = Verification()
    for name, weight in WEIGHTS.items():
        verification.check(name, CheckResult(result["scores"][name],
                           f"Expert item {name}; original scoped vetoes: {result['vetoes']}",
                           {"evidence": result["details"].get(name), "before_global_veto": result["raw_scores"][name]}),
                           weight=weight)
    verification.stat("expert_score_100", result["expert_score"])
    verification.stat("final_score_100", result["final_score"])
    verification.stat("passed", int(result["passed"]))
    verification.stat("veto_count", len(result["vetoes"]))
    for name, value in result["spatial_quality"].items():
        verification.stat(name, value)
    verification.aggregate("overall", inputs=list(WEIGHTS))
    verification.write()


if __name__ == "__main__":
    verify_output(Path("/home/user/output"), Path("/home/user/input"), Path(__file__).parent / "assets")
