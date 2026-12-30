#!/usr/bin/env bash
set -euo pipefail
/home/user/software/venv/bin/python /opt/wu/smoke.py
/home/user/software/venv/bin/python - <<'PY'
from pathlib import Path

source = Path('assets/mandarin.json')
destination = Path('/home/user/output/mandarin.json')
destination.write_bytes(source.read_bytes())
PY
