#!/usr/bin/env bash
set -euo pipefail
mkdir -p /home/user/workspace/work /home/user/workspace/output
export TMPDIR=/home/user/workspace/work/image-build
mkdir -p "$TMPDIR"
export TMP="$TMPDIR" TEMP="$TMPDIR" QTWEBENGINE_DISABLE_SANDBOX=1 LIBGL_ALWAYS_SOFTWARE=1
xvfb-run -a /opt/slicer/Slicer --no-splash --no-main-window --disable-settings --ignore-slicerrc --python-script /opt/vif-environment.py
chown root:root / /home
chmod 0755 / /home
chown -R root:root /home/user/workspace
chmod -R u=rwX,go=rX /home/user/workspace
chmod 0555 /home/user/workspace/input
chmod 0444 /home/user/workspace/input/*
chown -R user:user /home/user/workspace/work /home/user/workspace/output
chown root:user /home/user
chmod 1770 /home/user
