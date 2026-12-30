#!/usr/bin/env bash
set -euo pipefail
python3 reports.py
xvfb-run -a /opt/slicer/Slicer --no-splash --no-main-window --disable-settings --ignore-slicerrc --python-script "$PWD/build.py"
test -s /home/user/work/oracle-native-reopen.json
