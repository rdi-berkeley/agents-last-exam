#!/usr/bin/env bash
set -euo pipefail
# -I would also drop PYTHONPATH, which _brew_stage.py uses to provide the bundled ale_verify.
# -s -P keep the isolation that matters here: no user site-packages, no script dir on sys.path.
exec python3 -s -P verify.py
