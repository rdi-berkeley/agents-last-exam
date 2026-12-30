#!/usr/bin/env bash
set -euo pipefail
python /opt/chem-smoke.py
exec python oracle.py
