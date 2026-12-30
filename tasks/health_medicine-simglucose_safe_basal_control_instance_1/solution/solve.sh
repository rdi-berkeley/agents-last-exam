#!/usr/bin/env bash
# Reference solution: the eligible controller of v1.1's gemini-4-carbon run (exactly
# reconstructed from its trajectory: an online Bayesian basal/sensitivity estimator with a
# settle-BG MPC, NumPy only, built from public information). It is checked first with the
# public evaluator on one public dev episode of each dev patient, through the same isolated runner as the hidden
# evaluation, offline and as the agent account.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
base=/media/user/data/agenthle/health_medicine/simglucose_safe_basal_control_instance_1/base
sub=$base/output/submission
mkdir -p "$sub"
cp "$here/submission/controller.py" "$here/submission/metadata.json" "$sub/"
work=$(mktemp -d)
python - "$base/input/public/dev_episode_specs.json" "$work/six.json" <<'PY'
import json, sys
manifest = json.load(open(sys.argv[1]))
manifest["episodes"] = manifest["episodes"][::4]  # one episode of each dev patient
json.dump(manifest, open(sys.argv[2], "w"))
PY
python "$base/input/public/evaluate_public.py" --submission-dir "$sub" --episodes "$work/six.json" \
    --output "$work/summary.json" --jobs 4
python - "$work/summary.json" <<'PY'
import json, sys
episodes = json.load(open(sys.argv[1]))["episodes"]
failed = [row for row in episodes if str(row["failure_reason"]).startswith(("controller", "nonfinite", "action"))]
assert len(episodes) == 6 and not failed, failed
PY
rm -rf "$work"
