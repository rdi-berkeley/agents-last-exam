#!/usr/bin/env bash
set -euo pipefail
python3 environment_check.py
exec python3 solve.py
