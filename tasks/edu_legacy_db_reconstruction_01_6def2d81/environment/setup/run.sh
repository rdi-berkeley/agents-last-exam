#!/usr/bin/env bash
set -euo pipefail
python3 /opt/edu/mysql_service.py start --root /home/user/work/mysql
chown -R user:user /home/user/work /home/user/output
