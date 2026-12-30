#!/usr/bin/env bash
set -euo pipefail
export QT_QPA_PLATFORM=offscreen
export PYTHONDONTWRITEBYTECODE=1
export PYTHONFAULTHANDLER=1
exec /usr/bin/python3 export_reference.py
