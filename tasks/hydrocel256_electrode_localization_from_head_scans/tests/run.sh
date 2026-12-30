#!/usr/bin/env bash
set -euo pipefail
chown root:root "$(pwd)"
chmod 700 "$(pwd)"
exec python3 verify.py
