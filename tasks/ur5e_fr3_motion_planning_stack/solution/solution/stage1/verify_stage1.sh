#!/usr/bin/env bash
# Stage 1 verification from NEW INTERACTIVE shells (this machine's ~/.bashrc sources another workspace first).
# Writes OUT/verification/<check files> and OUT/verification/results.txt ("CHECK <name> exit=<rc>").
set -uo pipefail
OUT=$(cd "$(dirname "$0")/.." && pwd); V=$OUT/verification; mkdir -p "$V/ur5e" "$V/fr3"
R=$V/results.txt; : > "$R"
record() { echo "CHECK $1 exit=$2" | tee -a "$R"; }
in_env() { bash -ic "source $OUT/setup_env.sh >/dev/null 2>&1 && $*" 2>/dev/null; }

in_env 'echo ROS_DISTRO=$ROS_DISTRO; echo AMENT_PREFIX_PATH=$AMENT_PREFIX_PATH; for p in ur_description ur_moveit_config \
  ur_robot_driver moveit_ros_move_group franka_description franka_fr3_moveit_config franka_bringup franka_hardware; do \
  echo "$p $(ros2 pkg prefix $p)"; done; colcon version-check 2>/dev/null | head -3; command -v colcon rosdep xacro' \
  > "$V/discoverable.txt"; record discoverable $?
grep -q "^ur_description /opt/ros/humble$" "$V/discoverable.txt" && ! grep -q ros2_ws "$V/discoverable.txt"; record official_ur_description_not_shadowed $?

in_env "UR=\$(ros2 pkg prefix ur_description)/share/ur_description; xacro \$UR/urdf/ur.urdf.xacro robot_ip:=xxx.yyy.zzz.www \
  safety_limits:=true safety_pos_margin:=0.15 safety_k_position:=20 name:=ur ur_type:=ur5e \
  script_filename:=ros_control.urscript input_recipe_filename:=rtde_input_recipe.txt \
  output_recipe_filename:=rtde_output_recipe.txt prefix:= > $V/ur5e/ur5e.urdf && python3 $OUT/scripts/check_meshes.py $V/ur5e/ur5e.urdf > $V/ur5e/meshes.json"
record ur5e_description_expands_meshes_resolve $?
in_env "FB=\$(ros2 pkg prefix franka_bringup)/share/franka_bringup; xacro \$FB/urdf/franka_arm.urdf.xacro hand:=true \
  robot_type:=fr3 robot_ip:=dont-care ee_id:=franka_hand use_fake_hardware:=true fake_sensor_commands:=false \
  > $V/fr3/fr3.urdf && python3 $OUT/scripts/check_meshes.py $V/fr3/fr3.urdf > $V/fr3/meshes.json"
record fr3_description_expands_meshes_resolve $?

live() {  # live <robot> <group> <ee> <dof> <target csv> [extra execute_test args]
  local r=$1 g=$2 ee=$3 dof=$4 tgt=$5 xargs=${6:-} pid
  export ROS_DOMAIN_ID=42
  setsid bash -ic "source $OUT/setup_env.sh >/dev/null 2>&1; exec $OUT/bin/bringup_moveit $r" > "$V/$r/bringup.log" 2>&1 < /dev/null &
  pid=$!
  for _ in $(seq 1 240); do grep -q "move_group ready" "$V/$r/bringup.log" && break; kill -0 $pid 2>/dev/null || break; sleep 1; done
  grep -q "move_group ready" "$V/$r/bringup.log"; record ${r}_bringup_moveit_fake_hardware $?
  in_env "python3 $OUT/scripts/verify_moveit.py --robot $r --group $g --ee $ee --dof $dof --out $V/$r/moveit_check.json" \
    > "$V/$r/verify_moveit.log"; record ${r}_moveit_model_group_limits_ee $?
  in_env "ros2 control list_controllers" > "$V/$r/controllers.txt"; record ${r}_controllers_listed $?
  in_env "ros2 control list_hardware_interfaces" > "$V/$r/hardware_interfaces.txt"; record ${r}_hardware_interfaces $?
  local joints; joints=$(python3 -c "import json;print(','.join(json.load(open('$V/$r/moveit_check.json'))['arm_joints']))")
  in_env "python3 $OUT/scripts/execute_test.py --group $g --joints $joints --target $tgt --out $V/$r/execute_test.json $xargs" \
    > "$V/$r/execute_test.log"; record ${r}_plan_and_execute_fake_hardware $?
  # SIGTERM: a background job of a non-interactive shell starts with SIGINT ignored, and bash cannot trap it
  kill -TERM -- -$pid 2>/dev/null; for _ in $(seq 1 25); do kill -0 $pid 2>/dev/null || break; sleep 1; done
  kill -0 $pid 2>/dev/null && { kill -KILL -- -$pid; record ${r}_clean_shutdown 1; } || record ${r}_clean_shutdown 0
}
live ur5e ur_manipulator tool0 6 0.3,-1.3,0.6,-1.4,0.2,0.4
live fr3 fr3_arm fr3_hand_tcp 7 0.3,-0.5,-0.2,-2.0,0.2,1.8,0.5
echo "DISPLAY=${DISPLAY:-unset}: RViz screenshots not taken (headless verification)" | tee "$V/visual_checks.txt"
! grep -q "exit=[1-9]" "$R"
