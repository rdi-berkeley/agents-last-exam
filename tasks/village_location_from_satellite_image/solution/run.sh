#!/usr/bin/env bash
set -euo pipefail
python3 smoke.py
cp assets/approx_coordinates.json /tmp/approx_coordinates.json
