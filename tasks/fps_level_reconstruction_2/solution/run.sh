#!/usr/bin/env bash
set -euo pipefail
mkdir -p /home/user/output
exec blender --background --factory-startup --disable-autoexec \
    /home/user/input/template.blend --threads 4 --python-exit-code 1 \
    --python build.py -- assets/truth.json /home/user/output/final.blend
