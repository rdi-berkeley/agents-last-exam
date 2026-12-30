#!/usr/bin/env bash
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
sed -i 's/jammy/noble/g' /etc/apt/sources.list
find /etc/apt/sources.list.d -type f -exec sed -i 's/jammy/noble/g' {} +
apt-get -o APT::Update::Error-Mode=any update
apt-get -y -o Dpkg::Options::=--force-confold full-upgrade
apt-get install -y --no-install-recommends ca-certificates curl gnupg locales \
  g++ pkg-config iproute2 time zstd unzip util-linux \
  python3 python3-pip python3-numpy python3-scipy python3-yaml python3-pil \
  python3-xlib python3-dbusmock python3-venv
curl -fsSL https://raw.githubusercontent.com/ros/rosdistro/master/ros.key \
  -o /usr/share/keyrings/ros-archive-keyring.gpg
printf '%s\n' 'deb [arch=amd64 signed-by=/usr/share/keyrings/ros-archive-keyring.gpg] http://packages.ros.org/ros2/ubuntu noble main' > /etc/apt/sources.list.d/ros2.list
apt-get -o APT::Update::Error-Mode=any update
apt-get install -y --no-install-recommends ros-jazzy-ros-base \
  ros-jazzy-navigation2 ros-jazzy-nav2-smac-planner ros-jazzy-rviz2 \
  ros-jazzy-gz-sim-vendor ros-jazzy-gz-plugin-vendor ros-jazzy-gz-tools-vendor \
  ros-jazzy-gz-dartsim-vendor ros-jazzy-rmw-fastrtps-cpp \
  ros-jazzy-rosidl-runtime-py ros-jazzy-tf2-ros ros-jazzy-visualization-msgs
ln -sfn /usr/bin/python3 /usr/local/bin/python3
find /usr/local/bin -maxdepth 1 -type f -name '*gnome*' -exec sed -i 's|/usr/bin/python3.10|/usr/bin/python3|g' {} +
python3 -c 'import sys, numpy, scipy, yaml, PIL, Xlib; assert sys.version_info >= (3, 12)'
set +u
source /opt/ros/jazzy/setup.bash
set -u
python3 -c 'import rclpy; from nav2_msgs.action import ComputePathToPose'
rm -rf /var/lib/apt/lists/*
