from pathlib import Path

from ale_verify import CheckResult, EvidenceReference, Verification
from scoring import evaluate


def record_results(output, results):
    verification = Verification()
    for panel, result in results.items():
        evidence = ()
        if "sha256" in result:
            evidence = (EvidenceReference(
                kind="file",
                location=str(output / f"{panel}.k"),
                sha256="sha256:" + result["sha256"],
                size_bytes=result["bytes"],
            ),)
        verification.check(panel, CheckResult(
            score=result["score"],
            diagnostic=result["reason"],
            raw_value=result,
            evidence=evidence,
        ))
    verification.aggregate("overall")
    verification.write()


def main():
    output = Path("/home/user/output")
    record_results(output, evaluate(output, Path("assets/truth")))


if __name__ == "__main__":
    main()
