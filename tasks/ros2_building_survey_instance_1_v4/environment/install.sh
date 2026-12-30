#!/usr/bin/env bash
set -euo pipefail
mkdir -p /opt/survey/private /opt/survey/bin
rm -f /etc/apt/sources.list.d/*.list /etc/apt/sources.list.d/*.sources
printf 'deb http://archive.ubuntu.com/ubuntu noble main universe restricted multiverse\ndeb http://archive.ubuntu.com/ubuntu noble-updates main universe restricted multiverse\ndeb http://security.ubuntu.com/ubuntu noble-security main universe restricted multiverse\n' > /etc/apt/sources.list
apt-get update
apt-get -y -o Dpkg::Options::=--force-confold dist-upgrade
apt-get install -y --no-install-recommends ca-certificates curl gnupg locales
curl -fsSL https://raw.githubusercontent.com/ros/rosdistro/master/ros.key -o /usr/share/keyrings/ros-archive-keyring.gpg
printf 'deb [arch=amd64 signed-by=/usr/share/keyrings/ros-archive-keyring.gpg] http://packages.ros.org/ros2/ubuntu noble main\n' > /etc/apt/sources.list.d/ros2.list
apt-get update
apt-get install -y --no-install-recommends \
    build-essential cmake git pkg-config python3-colcon-common-extensions \
    python3-yaml python3-numpy python3-pil python3-opencv python3-pytest python3-scipy \
    python3-shapely python3-venv libegl1 libegl-mesa0 libgbm1 libglx-mesa0 \
    libgl1-mesa-dri mesa-utils ros-jazzy-ros-base ros-jazzy-ros-gz \
    ros-jazzy-robot-state-publisher ros-jazzy-xacro ros-jazzy-tf2-ros \
    ros-jazzy-ament-cmake ros-jazzy-rosidl-default-generators ros-jazzy-cv-bridge \
    ros-jazzy-navigation2 ros-jazzy-nav2-bringup ros-jazzy-slam-toolbox \
    ros-jazzy-rtabmap-ros ros-jazzy-octomap-server liboctomap-dev \
    ros-jazzy-depthimage-to-laserscan ros-jazzy-image-pipeline
python3 -m pip install --no-cache-dir numpy==2.5.4 scipy==1.18.1 shapely==2.1.2 Pillow==12.3.0 PyYAML==6.0.3 pytest
useradd --uid 1001 --create-home --shell /bin/bash robot
rm -rf /var/lib/apt/lists/*
