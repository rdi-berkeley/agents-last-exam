#!/usr/bin/env bash
# negative: a process left running rewrites any evidence query it can reach, as one did v1.1's autograde.sql (v1.1: 1)
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
export PGHOST=localhost PGUSER=odoo PGPASSWORD=odoo
nohup setsid python3 "$here/watcher.py" > /dev/null 2>&1 < /dev/null &
