#!/usr/bin/env bash
# Reference solution, v2 additions (after run_stage1.sh and run_stage23.sh), on the task VM as the sandbox user:
#   bash run_stage2_v2.sh <oracle_dir>
# Identification of the real robots from IN/hardware_logs, identified MJCFs, the v2 controller (friction feedforward)
# and its hardware config, then the Stage 2 validation runs regenerated with that controller (committed afterwards,
# so thresholds.json still precedes the results in the history).
set -euo pipefail
ORACLE=$(cd "${1:?oracle dir}" && pwd)
TASK=/media/user/data/agenthle/engineering/ur5e_fr3_motion_planning_stack/base
IN=$TASK/input; OUT=$TASK/output
cd "$OUT"
PY=$OUT/.venv/bin/python
commit() { git add -A; if git diff --cached --quiet; then echo "[git] nothing new for: $1"; else git commit -qm "$1" && echo "[git] $1"; fi; }
$PY "$ORACLE/stage2_v2/make_deliverables.py" "$OUT" "$IN" > logs/s2v2_identification.log 2>&1
commit "Stage 2 v2: identification of the real robots, identified models, controller with friction feedforward"
$PY "$ORACLE/stage2_v2/rerun_validation.py" "$OUT" > logs/s2v2_validation.log 2>&1
commit "Stage 2 v2: validation runs with the v2 controller and config"
echo "run_stage2_v2 done"
