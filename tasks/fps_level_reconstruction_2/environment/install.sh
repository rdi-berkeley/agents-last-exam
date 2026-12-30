#!/usr/bin/env bash
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y --no-install-recommends \
    ca-certificates curl xz-utils ffmpeg \
    libxi6 libxrender1 libxxf86vm1 libxfixes3 libxkbcommon0 libxkbcommon-x11-0 \
    libsm6 libice6 libgl1 libegl1 libdbus-1-3 \
    libwayland-client0 libwayland-cursor0 libwayland-egl1 libdecor-0-0
rm -rf /var/lib/apt/lists/*
curl --fail --location --retry 3 \
    https://download.blender.org/release/Blender5.0/blender-5.0.1-linux-x64.tar.xz \
    --output /opt/blender-5.0.1-linux-x64.tar.xz
echo '8019580ee1b7262e505f4196a00237ccf743c88d205b38d34201510676e60b09  /opt/blender-5.0.1-linux-x64.tar.xz' | sha256sum --check -
tar -xJf /opt/blender-5.0.1-linux-x64.tar.xz -C /opt
rm /opt/blender-5.0.1-linux-x64.tar.xz
ln -s /opt/blender-5.0.1-linux-x64/blender /usr/local/bin/blender
python3 -m pip install --no-cache-dir \
    numpy==2.2.6 scipy==1.15.3 opencv-python-headless==4.11.0.86 Pillow==11.3.0
python3 -c 'import sys, numpy, scipy, cv2, PIL; assert sys.version_info >= (3, 12)'
blender --version
