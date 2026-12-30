#!/usr/bin/env bash
set -euo pipefail
# -I would also drop PYTHONPATH, which _brew_stage.py uses to provide the bundled ale_verify.
# -s keeps user site-packages out; the script dir (tests/, for rules.py) stays on sys.path.
exec python3 -s verify.py
