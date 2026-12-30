#!/usr/bin/env bash
# Separate verification in a fresh VM of the Task image: see verify.py. ORBIT_VERIFY_PYTHON is
# the image's Ubuntu python3.12, which carries only orbit_verify; the steps that read the
# submission run under /opt/ale-kratos/bin/python as an unprivileged account.
set -euo pipefail
export PYTHONUTF8=1
exec "$ORBIT_VERIFY_PYTHON" verify.py
