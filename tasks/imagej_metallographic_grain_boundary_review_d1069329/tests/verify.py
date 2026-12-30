from pathlib import Path
import time

from ale_verify import CheckResult, Verification
from scoring import evaluate


def main():
    started = time.monotonic()
    rewards, details = evaluate(
        Path("/home/user/submission"), Path("assets"),
        Path("InspectGrains.java"), Path("/opt/grain-tools/ij.jar"),
    )
    verification = Verification()
    verification.check("boundary_recovery", CheckResult(rewards["boundary_recovery"], "One-to-one grain recovery weighted by complete-area and boundary agreement within two pixels of either per-identity reference contour; out-of-scope submissions are false positives", details["recovery"]), weight=90)
    verification.check("roi_archives", CheckResult(rewards["roi_archives"], "Both native ROI collections reopen with valid, unique, non-overlapping areas", details["native"]), weight=5)
    verification.check("overlay_tiffs", CheckResult(rewards["overlay_tiffs"], "Both TIFFs preserve original RGB and carry matching editable named areas", details["diagnostics"]), weight=5)
    verification.aggregate("overall")
    verification.stat("verify_seconds", time.monotonic() - started)
    verification.write()


if __name__ == "__main__":
    main()
