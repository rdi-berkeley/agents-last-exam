#!/usr/bin/env bash
set -euo pipefail
/opt/audio/bin/python /opt/audio/smoke.py
exec /opt/audio/bin/python solve.py
