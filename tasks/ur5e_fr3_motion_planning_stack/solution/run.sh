#!/usr/bin/env bash
set -euo pipefail
export PATH=/usr/bin:/bin:/usr/sbin:/sbin:/usr/local/bin
export HOME=/home/user USER=user
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 MUJOCO_GL=osmesa
stage=$(pwd)
work=$(mktemp -d)
finish() {
  status=$?
  if [ "$status" -ne 0 ]; then
    find /home/user/output/logs -maxdepth 1 -type f -printf '%T@ %p\n' | sort -nr | head -3 | cut -d' ' -f2- | while read -r log; do
      printf '\nFAILED RUN LOG: %s\n' "$log"
      tail -80 "$log"
    done
    rm -rf /home/user/output/ws/build /home/user/output/ws/log
    /usr/bin/python3.10 "$work/materialize_output.py" /home/user/output || true
  fi
  rm -rf "$work"
}
trap finish EXIT
cp -a "$stage/solution/." "$work/"
cp "$stage/repair_fr3.py" "$work/repair_fr3.py"
cp "$stage/assets/project_code.tar" "$work/project_code.tar"
if [ -f "$stage/assets/environment-output.tar.gz" ]; then
  mkdir -p /home/user/output
  tar -xzf "$stage/assets/environment-output.tar.gz" -C /home/user/output
  cp "$stage/solution/stage3/collision.py" /home/user/output/stage3/rmp_plan/collision.py
  cp "$stage/solution/stage4/cell_mj.py" /home/user/output/stage4/cell_mj.py
  sudo bash "$stage/restore_runtime.sh"
  /usr/bin/python3.10 "$stage/repair_fr3.py" /home/user/output "$stage/solution"
  bash /home/user/output/scripts/verify_stage1.sh
  /usr/bin/python3.10 /home/user/output/scripts/write_verification_md.py /home/user/output
  /usr/bin/python3.10 "$stage/refresh_report.py" /home/user/output
  set +u
  source /home/user/output/setup_env.sh
  set -u
  /usr/bin/python3.10 "$stage/capture_rviz.py"
  git -C /home/user/output add config/fr3_mock_controllers.yaml launch/fr3_mock.launch.py bin/bringup_moveit scripts verification environment_setup.md verification.md stage3/rmp_plan/collision.py stage3/README.md stage4/cell_mj.py stage4/README.md
  git -C /home/user/output commit -qm 'Repair mock execution and full fixed-base collision coverage'
  /usr/bin/python3.10 "$work/materialize_output.py" --pack /home/user/output
  exit 0
fi
bash "$work/stage1/run_stage1.sh" "$work"
set +u
source /home/user/output/setup_env.sh
set -u
/usr/bin/python3.10 "$stage/capture_rviz.py"
bash "$work/run_stage23.sh" "$work"
bash "$work/run_stage2_v2.sh" "$work"
bash "$work/run_stage4.sh" "$work"
/usr/bin/python3.10 "$stage/refresh_report.py" /home/user/output
rm -rf /home/user/output/ws/build /home/user/output/ws/log
/usr/bin/python3.10 "$work/materialize_output.py" --pack /home/user/output
