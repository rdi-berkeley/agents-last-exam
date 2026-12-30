#!/usr/bin/env bash
set -euo pipefail
python3 check_environment.py
cp assets/answer.txt /home/user/output/answer.txt
