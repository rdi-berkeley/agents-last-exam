#!/usr/bin/env bash
# Reference solution, Stages 2 and 3, on the task VM (offline, as the sandbox user), after run_stage1.sh:
#   bash run_stage23.sh <oracle_dir>
# Replays the project's Stage 2/3 pipeline inside OUT and adds the task-format layer (api/, bin/, contract files).
# Commit order: thresholds.json before the Stage 2 results; benchmark.json before the Stage 3 benchmark results.
set -euo pipefail
export USER=${USER:-$(id -un)}
ORACLE=$(cd "${1:?oracle dir}" && pwd)
TASK=/media/user/data/agenthle/engineering/ur5e_fr3_motion_planning_stack/base
IN=$TASK/input; OUT=$TASK/output; SW=$TASK/software
cd "$OUT"
L="$OUT/scripts/run_logged.sh"
commit() { git add -A; if git diff --cached --quiet; then echo "[git] nothing new for: $1"; else git commit -qm "$1" && echo "[git] $1"; fi; }
done_() { [ -f "$OUT/logs/.oracle_$1.done" ]; }       # resumable: each block leaves a marker when it has completed
mark() { touch "$OUT/logs/.oracle_$1.done"; }

# ---- task Python runtime (offline wheels) and the project code
if ! done_ code; then
[ -x .venv/bin/python ] || bash "$SW/make_python_env.sh" "$OUT/.venv" > logs/s2_00_python_env.log 2>&1
tar -C "$OUT" -xf "$ORACLE/project_code.tar"
grep -rlE 'ale_rmp|ws_humble' stage2 stage3 scripts/lib_launch.sh scripts/run_logged.sh --include=*.py --include=*.sh --include=*.yaml \
  | xargs sed -i -e "s#\$HOME/ale_rmp#$OUT#g" -e "s#/home/jixia/ale_rmp#$OUT#g" -e "s#~/ale_rmp#$OUT#g" -e "s#ws_humble#ws#g"
sed -i -e 's#^log=.*#log='"$OUT"'/logs/$name.log#' -e 's#"$HOME/ale_rmp/logs/#"'"$OUT"'/logs/#' scripts/run_logged.sh
chmod +x scripts/*.sh stage2/scripts/*.sh stage2/tools/*.sh stage3/scripts/*.sh
ln -sfn "$OUT/.venv" "$OUT/stage2/.venv"
python3 "$ORACLE/stage2/patch_controller.py" stage2/rmp_sim/controller.py
sed -i "s#'model_info.json'#'build_info.json'#g" stage2/rmp_sim/model_adapter.py stage2/tools/build_models.py stage2/tools/make_reports.py
sed -i 's#MUJOCO_GL=glfw#MUJOCO_GL=osmesa#g' stage3/scripts/s3_70_render.sh stage3/tools/render_paths.py
cp "$ORACLE/stage3/scene_convert.py" stage3/rmp_plan/
cp "$ORACLE/stage3/collision.py" stage3/rmp_plan/
cp "$ORACLE/stage3/task_cli.py" "$ORACLE/stage3/moveit_apply.py" stage3/tools/
cp "$ORACLE/stage2/contract_stage2.py" "$ORACLE/stage3/contract_stage3.py" scripts/
mkdir -p api && cp "$ORACLE"/api/*.py api/ && cp "$ORACLE"/bin/* bin/ && chmod +x bin/*
cat >> .gitignore <<'GI'
stage2/.venv
stage3/generated/
GI
mark code; fi

# ---- Stage 2: models, FK comparison, declared thresholds + configs, validation runs
if ! done_ s2_declare; then
  cd "$OUT/stage2"
  $L stage2_02_export_descriptions tools/export_stage1_descriptions.sh
  $L stage2_03_build_models .venv/bin/python tools/build_models.py --model all
  $L stage2_04_check_model .venv/bin/python tools/check_model.py --model all
  $L stage2_05_fk_compare_ur5e scripts/s2_05_fk_compare.sh ur5e
  $L stage2_05_fk_compare_fr3 scripts/s2_05_fk_compare.sh fr3
  cd "$OUT"
  .venv/bin/python scripts/contract_stage2.py declare
  commit "Stage 2: MuJoCo models, shared controller, controller configs and pass thresholds (declared before any validation run)"
  mark s2_declare
fi
if ! done_ s2_results; then
  cd "$OUT"
  [ -f logs/stage2_10_freeze_thresholds.log ] || $L stage2_10_freeze_thresholds stage2/scripts/s2_10_freeze_thresholds.sh
  cd "$OUT/stage2"
  if ! done_ s2_runs; then
    $L stage2_20_validation_ur5e scripts/s2_20_run_validation.sh ur5e
    $L stage2_20_validation_fr3 scripts/s2_20_run_validation.sh fr3
    $L stage2_30_interface_tests .venv/bin/python tools/test_interfaces.py
    $L stage2_22_overshoot .venv/bin/python tools/overshoot.py
    mark s2_runs
  fi
  $L stage2_40_make_reports .venv/bin/python tools/make_reports.py     # reads the project's own metrics files
  cd "$OUT"
  .venv/bin/python scripts/contract_stage2.py results
  commit "Stage 2: obstacle-free validation runs (pose holding, tracking) for both robots"
  mark s2_results
fi

# ---- Stage 3: scenes, collision checking, planners; freeze; benchmark
if ! done_ s3_freeze; then
  cd "$OUT"
  .venv/bin/python scripts/contract_stage3.py scenes
  cd "$OUT/stage3"
  for m in ur5e fr3; do $L stage3_10_scenes_$m scripts/s3_10_scenes.sh $m; done
  for m in ur5e fr3; do $L stage3_15_acm_review_$m scripts/s3_15_acm_review.sh $m; done
  for m in ur5e fr3; do $L stage3_20_regression_$m scripts/s3_20_regression.sh $m; done
  $L stage3_30_planner_tests ../stage2/.venv/bin/python -u tools/test_planners.py
  cd "$OUT"
  .venv/bin/python scripts/contract_stage3.py freeze
  commit "Stage 3: scenes, collision checking, shared A*/RRT; benchmark settings frozen before the final runs"
  mark s3_freeze
fi
cd "$OUT/stage3"
if ! done_ s3_bench; then
  $L stage3_40_freeze scripts/s3_40_freeze.sh
  for m in ur5e fr3; do $L stage3_50_benchmark_$m scripts/s3_50_benchmark.sh $m; done
  mark s3_bench
fi
if ! done_ s3_moveit; then
  for m in ur5e fr3; do $L stage3_60_moveit_paths_$m scripts/s3_60_moveit_paths.sh $m; done
  mark s3_moveit
fi
if ! done_ s3_render; then
  for m in ur5e fr3; do $L stage3_70_render_$m scripts/s3_70_render.sh $m || true; done
  mark s3_render
fi
[ -f results/mesh_hull_excess.json ] || $L stage3_12_mesh_hull_excess ../stage2/.venv/bin/python tools/mesh_hull_excess.py
if ! done_ s3_reports; then            # the project's report generator reads its own result files: run it BEFORE the
  $L stage3_80_reports ../stage2/.venv/bin/python tools/make_reports.py     # conversion to the task formats
  mark s3_reports
fi
cd "$OUT"
.venv/bin/python scripts/contract_stage3.py results
mkdir -p stage3/figures
for d in stage3/results/benchmark/*/*/figures; do m=$(basename "$(dirname "$(dirname "$d")")"); s=$(basename "$(dirname "$d")"); \
  mkdir -p "stage3/figures/$m/$s"; cp -r "$d"/. "stage3/figures/$m/$s/" 2>/dev/null || true; done
cp stage3/docs/task6_comparison.md stage3/docs/comparison_report.md
commit "Stage 3: benchmark results (A* + 10 RRT seeds, 3 scenarios, both robots), validation, figures, reports"
echo "stage 2/3 done"
