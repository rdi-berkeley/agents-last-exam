import hashlib
import sys
from pathlib import Path

from ale_verify import CheckResult, Verification

sys.path.insert(0, str(Path(__file__).resolve().parent))
from rules import assess, load_season


SEASON_SHA256 = "f5455a1ff0593e03fb1a654f24b6503a72e5ca3bcac48c52de4adbb57577f637"


def inspect_schedule(candidate, season):
    if hashlib.sha256(season.read_bytes()).hexdigest() != SEASON_SHA256:
        raise ValueError("Trusted season identity mismatch")
    root = load_season(season)
    details = assess(candidate, root)
    score = min(1.0, 142 / (details["total_penalty"] + 1)) if details["feasible"] else 0.0
    return score, details


def main():
    score, details = inspect_schedule(
        Path("/home/user/output/schedule.json"),
        Path(__file__).resolve().parent / "assets" / "season.xml",
    )
    verification = Verification()
    verification.check("timetable_quality", CheckResult(score, "League timetable assessed", details))
    verification.stat("feasible", int(details["feasible"]))
    if details["feasible"]:
        for name in ("home_balance", "return_spacing", "total_penalty"):
            verification.stat(name, details[name])
    verification.aggregate("overall")
    verification.write()


if __name__ == "__main__":
    main()
