#!/usr/bin/env bash
# Separate verification in a fresh container of the Task image: see verify.py. ORBIT_VERIFY_PYTHON
# is a Python 3.12 or later with orbit_verify and nothing else the verifier needs; the steps that
# read the submission run under /opt/ale-kratos/bin/python as an unprivileged account.
set -euo pipefail
export PYTHONUTF8=1
exec "$ORBIT_VERIFY_PYTHON" verify.py
