"""Score output/submission.csv as v1.1 did: reward = clamp(1 - mean WIS / 389.80288, 0, 1).

The mean 95% interval WIS over the 208 non-US rows comes from evaluate_submission.py (v1.1's
evaluator), the finalized counts from assets/ground_truth_future_weeks.csv and the baseline
from assets/scoring_baseline.json: 389.80288 is the WIS of persistence (each location's last
as-of value, zero-width interval), so persistence scores 0 and the finalized counts score 1.
This verifier runs apart from the agent's machine and reads only the collected CSV; v1.1
loaded the evaluator, truth and baseline from an archive in the agent's task directory and
executed that evaluator.

A missing submission, anything other than a regular file, and every structural failure score 0
with the reason. A broken truth or baseline raises: that is a verifier error, never a 0.
"""

import json
import stat
from fractions import Fraction
from pathlib import Path

from orbit_verify import write
from evaluate_submission import evaluate_bytes, load_truth

SUBMISSION = Path(
    "/media/user/data/agenthle/health_medicine/flusight_offline_hosp_forecast_2024_12_14/base/output/submission.csv"
)

truth = load_truth(Path("assets/ground_truth_future_weeks.csv"))
baseline = json.loads(Path("assets/scoring_baseline.json").read_text(encoding="utf-8"))
baseline_wis = float(baseline["naive_baseline_metrics"]["primary_metric_mean_wis_95_excluding_us"])
if not 0 < baseline_wis < float("inf"):
    raise RuntimeError(f"Invalid baseline WIS {baseline_wis}")

try:
    mode = SUBMISSION.lstat().st_mode
except FileNotFoundError:
    mode = None

if mode is None:
    write({"reward": 0.0, "error": f"missing submission: {SUBMISSION}"})
elif not stat.S_ISREG(mode):
    write({"reward": 0.0, "error": f"submission is not a regular file: {SUBMISSION}"})
else:
    result = evaluate_bytes(SUBMISSION.read_bytes(), truth)
    if not result.pop("ok"):
        write({"reward": 0.0, "error": result["error"], "baseline_wis": baseline_wis})
    else:
        score = 1 - result.pop("mean_wis") / Fraction(baseline_wis)
        reward = float(min(Fraction(1), max(Fraction(0), score)))
        result["diagnostics"]["unrounded_reward"] = reward
        write({"reward": reward, "baseline_wis": baseline_wis, **result})
