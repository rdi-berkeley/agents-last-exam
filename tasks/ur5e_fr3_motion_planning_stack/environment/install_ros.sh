#!/usr/bin/env bash
# ROS 2 Humble core + MoveIt 2 + ros2_control + build tools, from the immutable ROS 2 Humble apt snapshot of 2026-08-07
# (http://snapshots.ros.org/humble/2026-08-07/ubuntu), so every ROS package version is fixed. Robot-specific packages
# (Universal Robots, Franka) are deliberately NOT installed: tasks ship them in their own offline input.
# Idempotent. Ubuntu 22.04 (jammy) amd64 only.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
SNAP_DATE=2026-08-07
SNAP_URL="http://snapshots.ros.org/humble/${SNAP_DATE}/ubuntu"
KEY_FPR=4B63CF8FDE49746E98FA01DDAD19BAB3CBF125EA        # "ROS Snapshot builder <rosbuild@ros.org>", expires 2027-06-01
ROS_PKGS="ros-humble-ros-base ros-humble-rviz2 ros-humble-moveit ros-humble-ros2-control ros-humble-ros2-controllers \
  ros-humble-xacro ros-humble-robot-state-publisher ros-humble-joint-state-publisher ros-humble-joint-state-publisher-gui \
  ros-humble-tf2-tools ros-humble-rmw-fastrtps-cpp"
TOOL_PKGS="python3-colcon-common-extensions python3-rosdep python3-vcstool build-essential cmake git python3-venv python3-pip \
  locales curl gnupg"
. /etc/os-release
[ "${VERSION_CODENAME:-}" = jammy ] || { echo "[pkg ros2-humble-moveit2-base] FATAL: needs Ubuntu 22.04 (jammy), found ${VERSION_CODENAME:-?}" >&2; exit 1; }
[ "$(dpkg --print-architecture)" = amd64 ] || { echo "[pkg ros2-humble-moveit2-base] FATAL: amd64 only" >&2; exit 1; }

need=0
for p in $ROS_PKGS $TOOL_PKGS; do dpkg -s "$p" >/dev/null 2>&1 || need=1; done
if [ "$need" = 1 ]; then
  install -m 0755 -d /etc/apt/keyrings
  cat > /tmp/ros-snapshots.asc <<'KEYEOF'
-----BEGIN PGP PUBLIC KEY BLOCK-----
Version: Hockeypuck 2.2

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
=AY8Z
-----END PGP PUBLIC KEY BLOCK-----
KEYEOF
  gpg --batch --yes --dearmor -o /etc/apt/keyrings/ros-snapshots.gpg /tmp/ros-snapshots.asc 2>/dev/null \
    || { apt-get update && apt-get install -y gnupg && gpg --batch --yes --dearmor -o /etc/apt/keyrings/ros-snapshots.gpg /tmp/ros-snapshots.asc; }
  rm -f /tmp/ros-snapshots.asc
  gpg --batch --show-keys --with-colons /etc/apt/keyrings/ros-snapshots.gpg | grep -q "^fpr:::::::::${KEY_FPR}:" \
    || { echo "[pkg ros2-humble-moveit2-base] FATAL: snapshot key fingerprint mismatch" >&2; exit 1; }
  chmod a+r /etc/apt/keyrings/ros-snapshots.gpg
  echo "deb [arch=amd64 signed-by=/etc/apt/keyrings/ros-snapshots.gpg] ${SNAP_URL} jammy main" > /etc/apt/sources.list.d/ros2-humble-snapshot.list
  apt-get update
  apt-get install -y --no-install-recommends $TOOL_PKGS
  apt-get install -y $ROS_PKGS
  rm -rf /var/lib/apt/lists/*
fi
# UTF-8 locale (ROS 2 requirement)
locale -a 2>/dev/null | grep -qi '^en_US.utf8$' || { locale-gen en_US en_US.UTF-8 >/dev/null && update-locale LC_ALL=en_US.UTF-8 LANG=en_US.UTF-8; }
# rosdep database (needs network at image build time; tasks run offline). For root and for the sandbox user.
[ -f /etc/ros/rosdep/sources.list.d/20-default.list ] || rosdep init || true
rosdep update --rosdistro humble >/dev/null 2>&1 || echo "[pkg ros2-humble-moveit2-base] WARNING: rosdep update (root) failed"
if id user >/dev/null 2>&1; then
  sudo -u user -H rosdep update --rosdistro humble >/dev/null 2>&1 || echo "[pkg ros2-humble-moveit2-base] WARNING: rosdep update (user) failed"
fi
test -f /opt/ros/humble/setup.bash || { echo "[pkg ros2-humble-moveit2-base] FATAL: /opt/ros/humble missing" >&2; exit 1; }
v=$(dpkg-query -W -f='${Version}' ros-humble-moveit)
echo "[pkg ros2-humble-moveit2-base] OK (ros-humble-moveit $v, snapshot ${SNAP_DATE})"
