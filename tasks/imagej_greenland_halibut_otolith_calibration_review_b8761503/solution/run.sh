#!/usr/bin/env bash
set -euo pipefail
export PYTHONDONTWRITEBYTECODE=1
python3 preflight.py
cp assets/ages.csv /home/user/output/ages.csv
cp assets/winter_zones.zip /home/user/output/winter_zones.zip
