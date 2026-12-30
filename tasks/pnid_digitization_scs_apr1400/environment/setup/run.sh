#!/usr/bin/env bash
set -euo pipefail
runuser -u user -- bash -c 'cd /home/user && bash software/launch.sh'
python3 smoke.py
