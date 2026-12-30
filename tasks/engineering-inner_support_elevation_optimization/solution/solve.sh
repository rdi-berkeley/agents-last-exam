#!/usr/bin/env bash
# Reference solution, run live: the route of v1.1's qwen-w12 run (codex, xhigh, 20261111_075954,
# v1.1 reward 1.00) with its own final scripts in qwen_w12/, recovered from its trajectory
# (step_ids 252, 360, 372, 380, 390) and run in its recorded order: build the family, compute
# the common Stage 7 prefix with the supplied runner, branch the five cases from it in
# parallel, extract the monitors with the public result reader, then write the tables,
# figures and memo. The revised family joins the interior T before solving.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
BASE=/media/user/data/agenthle/engineering/inner_support_elevation_optimization/base
SOFTWARE=$BASE/software
FAMILY=$BASE/output/model_family_support_position
WORK=$HOME/qwen_w12
mkdir -p "$WORK"
for script in build_model4.py extract_results.py generate_deliverables.py update_plots.py verify_all.py; do
    sed "s#/tmp/test_family4#$WORK/test_family4#g" "$here/qwen_w12/$script" > "$WORK/$script"
done
cd "$WORK"
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MPLBACKEND=Agg

# step 252: the family (a stepped 8-vertex outer pit, hexahedral layered mesh)
python build_model4.py
python "$SOFTWARE/scripts/native_model_contract.py" "$WORK/test_family4"
# step 286: the common Stage 7 prefix
python "$SOFTWARE/scripts/native_family_runner.py" "$WORK/test_family4" "$WORK/test_family4/results/prefix" \
    --position 0 --until stage7 --max-iterations 1000 --write-checkpoints > "$WORK/prefix.log" 2>&1
# step 294: the three inputs and the prefix into the deliverable directory
mkdir -p "$FAMILY/results"
for name in family.json Materials.json model.mdpa; do cp -p "$WORK/test_family4/$name" "$FAMILY/$name"; done
cp -r "$WORK/test_family4/results/prefix" "$FAMILY/results/prefix"
# step 324: the five suffixes in parallel from the branch checkpoint
pids=()
for pos in 0 1 2 3 4; do
    mkdir -p "$FAMILY/results/pos_${pos}m"
    python "$SOFTWARE/scripts/native_family_runner.py" "$FAMILY" "$FAMILY/results/pos_${pos}m" \
        --restart "$FAMILY/results/prefix/restart/branch" --position "$pos" --until full \
        --max-iterations 1000 > "$FAMILY/results/pos_${pos}m/run.log" 2>&1 &
    pids+=($!)
done
for pid in "${pids[@]}"; do wait "$pid"; done
# step 360: monitors from the native results (monitoring.csv/.tsv, independent_monitors.json)
python extract_results.py
# step 368: mirror each case without its restart checkpoints
python - "$FAMILY" <<'PY'
import shutil, sys
from pathlib import Path
family = Path(sys.argv[1])
for position in range(5):
    shutil.copytree(family / "results" / f"pos_{position}m", family / f"pos_{position}m",
                    ignore=shutil.ignore_patterns("restart"), dirs_exist_ok=True)
PY
# steps 372 and 384: answer.json, case_summary.csv, memo and figures
python generate_deliverables.py
python update_plots.py
mkdir -p "$FAMILY/tools"
cp extract_results.py generate_deliverables.py update_plots.py "$FAMILY/tools/"
# step 390: the run's own delivery checks
python verify_all.py
