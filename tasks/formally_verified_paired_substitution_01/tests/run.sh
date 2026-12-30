#!/usr/bin/env bash
set -euo pipefail
source /etc/profile.d/circuit-env.sh
exec python3 verify.py
