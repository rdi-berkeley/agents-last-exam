#!/usr/bin/env bash
# Project environment: ROS 2 Humble (/opt/ros/humble: ROS 2, MoveIt 2, official Universal Robots packages) as the
# underlay, then the FR3 workspace ws/install (franka_ros2 v2.7.1, franka_description 2.8.1, libfranka 0.20.4).
#
#     source <project>/setup_env.sh          (source it; do not execute it)
#
# This machine's ~/.bashrc already sources another project's workspace (~/ros2_ws, which contains a modified fork of
# ur_description). Sourcing the two setup files on top of that would leave the fork on AMENT_PREFIX_PATH, so this
# script first removes every ROS prefix other than /opt/ros/humble and this project's workspace from the environment.
(return 0 2>/dev/null) || { echo "setup_env.sh must be sourced: source ${BASH_SOURCE[0]}" >&2; exit 1; }

ALE_PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ALE_WS="$ALE_PROJECT_ROOT/ws"

if ! grep -qs '^VERSION_CODENAME=jammy' /etc/os-release; then
  echo "[setup_env] ERROR: ROS 2 Humble needs Ubuntu 22.04 (jammy)" >&2; return 1
fi
if [ -n "${ROS_DISTRO:-}" ] && [ "$ROS_DISTRO" != humble ]; then
  echo "[setup_env] ERROR: ROS_DISTRO=$ROS_DISTRO is already sourced; open a new terminal" >&2; return 1
fi
[ -f /opt/ros/humble/setup.bash ] || { echo "[setup_env] ERROR: /opt/ros/humble/setup.bash missing" >&2; return 1; }
[ -f "$ALE_WS/install/setup.bash" ] || { echo "[setup_env] ERROR: $ALE_WS/install/setup.bash missing (build the workspace: environment_setup.md)" >&2; return 1; }

# 1) foreign ROS prefixes = every AMENT/COLCON prefix already in the environment except the two this project uses
_ale_foreign=()
_ale_old_ifs=$IFS; IFS=:
for _p in ${AMENT_PREFIX_PATH:-} ${COLCON_PREFIX_PATH:-}; do
  case "$_p" in
    ""|/opt/ros/humble|"$ALE_WS"/install|"$ALE_WS"/install/*) ;;
    /|/usr|/usr/local|/opt) ;;                              # never strip system prefixes
    *) _ale_foreign+=("$_p") ;;
  esac
done
IFS=$_ale_old_ifs
_ale_strip() {   # remove entries under a foreign prefix from the path-like variable $1
  local _v=$1 _e _f _keep _out="" _ifs=$IFS
  IFS=:
  for _e in ${!_v}; do
    _keep=1
    for _f in "${_ale_foreign[@]}"; do case "$_e" in "$_f"|"$_f"/*) _keep=0;; esac; done
    [ -n "$_e" ] && [ $_keep = 1 ] && _out="${_out:+$_out:}$_e"
  done
  IFS=$_ifs
  if [ -n "$_out" ]; then export "$_v=$_out"; else unset "$_v"; fi
}
if [ ${#_ale_foreign[@]} -gt 0 ]; then
  echo "[setup_env] removing foreign ROS prefixes from the environment: ${_ale_foreign[*]}" >&2
  for _v in AMENT_PREFIX_PATH COLCON_PREFIX_PATH CMAKE_PREFIX_PATH LD_LIBRARY_PATH PATH PYTHONPATH PKG_CONFIG_PATH ROS_PACKAGE_PATH; do
    [ -n "${!_v:-}" ] && _ale_strip "$_v"
  done
fi
unset _p _v _ale_foreign _ale_old_ifs; unset -f _ale_strip

# 2) underlay, 3) overlay (the overlay was built against /opt/ros/humble only; its setup.bash re-sources that underlay)
source /opt/ros/humble/setup.bash
source "$ALE_WS/install/setup.bash"
export ALE_PROJECT_ROOT ALE_WS
export ROS_DOMAIN_ID="${ROS_DOMAIN_ID:-42}"     # keep the caller's domain; default 42 for interactive use
echo "[setup_env] ROS_DISTRO=$ROS_DISTRO ROS_DOMAIN_ID=$ROS_DOMAIN_ID overlay=$ALE_WS/install" >&2
