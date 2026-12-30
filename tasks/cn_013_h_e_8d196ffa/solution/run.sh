#!/usr/bin/env bash
set -euo pipefail
python3 /home/user/task/tools/verify_inputs.py
python3 check_inputs.py
python3 /home/user/task/tools/export.py assets/labels.csv /home/user/output
python3 /home/user/task/tools/validate.py /home/user/output
