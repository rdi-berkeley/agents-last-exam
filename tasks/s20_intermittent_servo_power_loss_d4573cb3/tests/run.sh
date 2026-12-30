#!/usr/bin/env bash
set -euo pipefail
exec xvfb-run -a python3 verify.py
