#!/usr/bin/env bash
set -euo pipefail
source /home/user/work/mysql.env
python3 build.py
python3 /home/user/output/runtime/demonstrate.py
