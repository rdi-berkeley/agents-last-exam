from pathlib import Path

from ale_verify import CheckResult, Verification

from audit import Reference, WEIGHTS, grade


def main():
    reference = Reference(Path(__file__).parent / "assets")
    result = grade(Path("/home/user/output"), Path("/home/user/input"), reference)
    verification = Verification()
    for name, weight in WEIGHTS.items():
        verification.check(name, CheckResult(
            score=result["scores"][name],
            diagnostic=f"{name}; active vetoes: {result['vetoes']}",
            raw_value=result["details"][name],
        ), weight=weight)
    verification.aggregate("overall")
    verification.stat("expert_passed", float(result["overall"] >= 0.60 and result["scores"]["P01"] == 1 and not result["vetoes"]))
    verification.write()


if __name__ == "__main__":
    main()
