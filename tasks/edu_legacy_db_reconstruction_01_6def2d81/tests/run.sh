#!/usr/bin/env bash
set -euo pipefail
export PYTHONDONTWRITEBYTECODE=1
python3 /opt/edu/mysql_service.py start --root "$PWD/work/mysql"
source "$PWD/work/mysql.env"
exec python3 verify.py
