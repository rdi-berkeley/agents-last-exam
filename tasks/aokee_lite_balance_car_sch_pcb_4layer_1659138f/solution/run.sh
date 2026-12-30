#!/usr/bin/env bash
set -euo pipefail
python3 compose.py
python3 export.py
