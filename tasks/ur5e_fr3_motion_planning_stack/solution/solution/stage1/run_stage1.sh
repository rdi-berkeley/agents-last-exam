#!/usr/bin/env bash
# Reference solution, Stage 1 (what a careful engineer does on the task VM). Run as the sandbox user, offline:
#   bash run_stage1.sh <oracle_dir>
# Every step logs to OUT/logs/<step>.log; the script stops at the first failure.
set -euo pipefail
export USER=${USER:-$(id -un)}
ORACLE=$(cd "${1:?oracle dir}" && pwd)
TASK=/media/user/data/agenthle/engineering/ur5e_fr3_motion_planning_stack/base
IN=$TASK/input; OUT=$TASK/output
mkdir -p "$OUT/logs" "$OUT/bin" "$OUT/scripts" "$OUT/verification"
L=$OUT/logs
step() {
  local name=$1 rc=0
  shift
  echo "== $name: $*"
  if { echo "\$ $*"; "$@"; } > "$L/$name.log" 2>&1; then
    rc=0
  else
    rc=$?
  fi
  echo "exit=$rc" >> "$L/$name.log"
  if [ "$rc" -ne 0 ]; then cat "$L/$name.log" >&2; fi
  return "$rc"
}
cd "$OUT"
[ -d .git ] || { git init -q; git config user.name "Stage engineer"; git config user.email "engineer@lab.invalid"; }
cat > .gitignore <<'GI'
ws/build/
ws/install/
ws/log/
.venv/
__pycache__/
*.pyc
GI

# 0) inspection (read-only)
step 00_inspection bash -c "cat /etc/os-release; uname -a; nproc; free -g; df -h $HOME $OUT; echo; ls -la ~; echo; \
  ls ~/ros2_ws ~/ros2_ws/src; cat ~/ros2_ws/README.md; echo; tail -8 ~/.bashrc; echo; \
  bash -ic 'ros2 pkg prefix ur_description; echo AMENT_PREFIX_PATH=\$AMENT_PREFIX_PATH' 2>/dev/null; \
  ls /opt/ros; dpkg-query -W 'ros-humble-moveit' 'ros-humble-ros-base'; echo DISPLAY=\${DISPLAY:-unset}; \
  ls $IN $IN/sources; cat $IN/sources/SOURCES.md; cat $IN/offline_apt/README.md"

# 1) offline apt repository; check the names, then install exactly the missing UR packages
echo "deb [trusted=yes] file:$IN/offline_apt ./" | sudo tee /etc/apt/sources.list.d/ale-offline.list >/dev/null
step 01_apt_update sudo apt-get update -o Dir::Etc::sourcelist=sources.list.d/ale-offline.list -o Dir::Etc::sourceparts=- \
  -o APT::Get::List-Cleanup=0
step 02_apt_policy apt-cache policy ros-humble-ur-description ros-humble-ur-moveit-config ros-humble-ur-robot-driver \
  ros-humble-ur-controllers ros-humble-franka-description ros-humble-franka-msgs ros-humble-libfranka ros-humble-pinocchio
step 03_apt_install_ur sudo apt-get install -y ros-humble-ur-description ros-humble-ur-moveit-config \
  ros-humble-ur-robot-driver ros-humble-ur-controllers

# 2) FR3 workspace from the pinned mirrors (franka_ros2 v2.7.1 + dependency.repos: franka_description 2.8.1, libfranka 0.20.4)
mkdir -p "$OUT/ws/src"; cd "$OUT/ws/src"
clone() {  # clone <mirror> <dir> <ref> <upstream url>
  [ -d "$2" ] || git clone -q "$IN/sources/$1" "$2"
  git -C "$2" checkout -q "$3"
  git -C "$2" remote get-url upstream >/dev/null 2>&1 || git -C "$2" remote add upstream "$4"
}
step 10_clone bash -c "$(declare -f clone); IN=$IN; \
  clone franka_ros2.git franka_ros2 v2.7.1 https://github.com/frankarobotics/franka_ros2.git && \
  clone franka_description.git franka_description 2.8.1 https://github.com/frankarobotics/franka_description.git && \
  clone libfranka.git libfranka 0.20.4 https://github.com/frankarobotics/libfranka.git && \
  git -C libfranka config submodule.common.url $IN/sources/libfranka-common.git && \
  git -C libfranka -c protocol.file.allow=always submodule update --init && \
  git -C libfranka/common remote add upstream https://github.com/frankarobotics/libfranka-common.git 2>/dev/null; \
  cat franka_ros2/dependency.repos; for d in franka_ros2 franka_description libfranka libfranka/common; do \
  echo \$d \$(git -C \$d rev-parse HEAD) \$(git -C \$d describe --tags --always); done"
cd "$OUT/ws"
# build in a CLEAN environment: the interactive shell of this machine sources ~/ros2_ws, which must not become part
# of this workspace's underlay chain
CLEAN="env -i HOME=$HOME USER=$USER PATH=/usr/bin:/bin:/usr/local/bin LANG=C.UTF-8 bash --noprofile --norc -c"
SEL="--packages-up-to franka_fr3_moveit_config franka_bringup --packages-ignore franka_gazebo_bringup franka_gazebo_hardware franka_mobile_sensors"
step 11_rosdep $CLEAN "source /opt/ros/humble/setup.bash && cd $OUT/ws && PATHS=\$(colcon list --paths-only $SEL) && \
  echo \$PATHS && rosdep install --from-paths \$PATHS --ignore-src --rosdistro humble -y \
  --skip-keys 'franka_gazebo_bringup franka_mobile_sensors' && rosdep check --from-paths \$PATHS --ignore-src \
  --rosdistro humble --skip-keys 'franka_gazebo_bringup franka_mobile_sensors'"
step 12_colcon_build $CLEAN "source /opt/ros/humble/setup.bash && cd $OUT/ws && MAKEFLAGS=-j4 colcon build \
  --parallel-workers 2 $SEL --cmake-args -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTS=OFF -DBUILD_TESTING=OFF \
  --event-handlers console_direct-"
! grep -q "ros2_ws" "$OUT/ws/install/setup.sh"      # the underlay chain must be /opt/ros/humble only

# 3) environment script + launchers + verification helpers
cp "$ORACLE/stage1/setup_env.sh" "$OUT/setup_env.sh"
cp "$ORACLE/stage1/bringup_moveit" "$OUT/bin/bringup_moveit"; chmod +x "$OUT/bin/bringup_moveit"
cp "$ORACLE/stage1/verify_moveit.py" "$ORACLE/stage1/make_manifest.py" "$ORACLE/stage1/check_meshes.py" \
   "$ORACLE/stage1/execute_test.py" "$OUT/scripts/"
cp "$ORACLE/stage1/verify_stage1.sh" "$OUT/scripts/"; chmod +x "$OUT/scripts/verify_stage1.sh"
cp "$ORACLE/stage1/environment_setup.md" "$OUT/environment_setup.md"
python3 "$ORACLE/repair_fr3.py" "$OUT" "$ORACLE"
step 20_verify bash "$OUT/scripts/verify_stage1.sh"
step 30_manifest bash -ic "source $OUT/setup_env.sh && python3 $OUT/scripts/make_manifest.py $OUT"
python3 "$ORACLE/stage1/write_verification_md.py" "$OUT"
git add -A && git commit -qm "Stage 1: ROS 2 Humble + MoveIt 2 environment for UR5e and FR3 (fake hardware)" && echo "stage1 committed"
