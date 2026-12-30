from pathlib import Path

from ale_verify import CheckResult, Verification

from grade import WEIGHTS, evaluate, load_context


def main():
    context = load_context(Path("assets"))
    report = evaluate(Path("/home/user/output"), context)
    verification = Verification()
    for name, weight in WEIGHTS.items():
        verification.check(
            name,
            CheckResult(report["scores"][name], report["diagnostics"][name], report["details"][name]),
            weight=weight,
        )
    verification.stat("evaluated_objects", len(context["objects"]))
    verification.stat("directed_edges", sum(map(len, context["neighbors"].values())))
    verification.stat("verification_seconds", report["elapsed_seconds"])
    verification.aggregate("overall")
    verification.write()


if __name__ == "__main__":
    main()
