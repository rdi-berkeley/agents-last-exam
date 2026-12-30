#!/usr/bin/env bash
set -euo pipefail
exec runuser -u user -- bash -c 'cd "$HOME"; exec python3 -' < readiness.py
