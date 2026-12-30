#!/usr/bin/env bash
set -euo pipefail
export PATH=/usr/bin:/bin:/usr/sbin:/sbin:/usr/local/bin
export DEBIAN_FRONTEND=noninteractive
input=/home/user/input/offline_apt
printf 'deb [trusted=yes] file:%s ./\n' "$input" > /etc/apt/sources.list.d/task-offline.list
apt-get update -o Dir::Etc::sourcelist=sources.list.d/task-offline.list -o Dir::Etc::sourceparts=- -o APT::Get::List-Cleanup=0
packages=()
for name in ros-humble-ur-description ros-humble-ur-moveit-config \
  ros-humble-ur-robot-driver ros-humble-ur-controllers ros-humble-pinocchio ros-humble-libfranka \
  ros-humble-ament-cmake-clang-format ros-humble-ament-cmake-clang-tidy \
  ros-humble-hardware-interface-testing libpoco-dev ros-humble-teleop-twist-joy \
  ros-humble-teleop-twist-keyboard python3-requests; do
  if ! dpkg-query -W -f='${Status}' "$name" 2>/dev/null | grep -q '^install ok installed$'; then
    packages+=("$name")
  fi
done
if [ "${#packages[@]}" -gt 0 ]; then
  apt-get install --no-upgrade -y "${packages[@]}"
fi
chmod -R a+rX /home/user/output
