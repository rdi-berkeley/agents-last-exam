#!/usr/bin/env bash
set -euo pipefail
export GNUPGHOME=/opt/fleet/key-check
mkdir -m 700 "$GNUPGHOME"
gpg --batch --dearmor -o /usr/share/keyrings/ros-archive-keyring.gpg /opt/fleet/ros-snapshot.asc
gpg --batch --show-keys --with-colons /usr/share/keyrings/ros-archive-keyring.gpg | grep 'fpr:::::::::4B63CF8FDE49746E98FA01DDAD19BAB3CBF125EA:'
echo 'deb [arch=amd64 signed-by=/usr/share/keyrings/ros-archive-keyring.gpg] http://snapshots.ros.org/humble/2026-08-07/ubuntu jammy main' > /etc/apt/sources.list.d/ros2.list
apt-get update -qq
apt-get install -y -qq --no-install-recommends \
  python3-colcon-common-extensions python3-rosdep \
  ros-humble-ros-base ros-humble-navigation2 ros-humble-nav2-bringup \
  ros-humble-tf-transformations
dpkg-query -W -f='${Version}' ros-humble-nav2-amcl | grep '^1.1.20-'
rm -rf /var/lib/apt/lists/*
