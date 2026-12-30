#!/usr/bin/env bash
set -euo pipefail
exec /opt/hydrocel/bin/python "$(dirname "$0")/regenerate.py" "$1" "$2"
