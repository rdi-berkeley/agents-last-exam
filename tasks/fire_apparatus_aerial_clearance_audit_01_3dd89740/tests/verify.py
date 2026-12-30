from pathlib import Path

from ale_verify import CheckResult, Verification

from audit import evaluate, load_reference


def main():
    reference = load_reference(Path("assets"))
    result = evaluate(Path("/home/user/output"), Path("/home/user/input"), reference)
    verification = Verification()
    for item_id, item in result["items"].items():
        verification.check(
            item_id,
            CheckResult(item["score"], item["detail"], item["evidence"]),
            weight=item["weight"],
        )
    verification.stat("points", result["points"])
    verification.stat("passed", float(result["passed"]))
    verification.stat("veto_count", len(result["vetoes"]))
    verification.aggregate("overall")
    verification.write()


if __name__ == "__main__":
    main()
