#!/usr/bin/env bash
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y --no-install-recommends \
    ffmpeg mpv poppler-utils epiphany-browser evince xz-utils curl ca-certificates \
    libopengl0 libpulse0 libxcb-cursor0 libxcb-icccm4 libxcb-keysyms1 \
    libxcb-shape0 libxkbcommon-x11-0 fonts-dejavu-core
python3 -m pip install --no-cache-dir numpy==2.2.6 Pillow==11.3.0
curl -fL --retry 3 \
    https://github.com/mltframework/shotcut/releases/download/v26.8.1/shotcut-linux-x86_64-26.8.1.txz \
    -o /tmp/shotcut.txz
echo 'c4befab2240964389df6139f00aae0b92949f398fd98083b922f3aabd8b7a844  /tmp/shotcut.txz' | sha256sum -c -
tar -xJf /tmp/shotcut.txz -C /opt
rm /tmp/shotcut.txz
ln -s /opt/Shotcut.app/shotcut /usr/local/bin/shotcut
printf '%s\n' '[Desktop Entry]' 'Type=Application' 'Name=Shotcut' \
    'Exec=/usr/local/bin/shotcut %F' 'Terminal=false' 'Categories=AudioVideo;Video;' \
    > /usr/share/applications/shotcut.desktop
mkdir -p /home/user/input /home/user/output
chown -R user:user /home/user/input /home/user/output
rm -rf /var/lib/apt/lists/*
