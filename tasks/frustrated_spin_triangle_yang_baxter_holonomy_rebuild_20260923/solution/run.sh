#!/usr/bin/env bash
set -euo pipefail
cp answers.json /home/user/output/answers.json
cp NOTES.md /home/user/output/NOTES.md
exec python3 /home/user/input/check.py --answers /home/user/output/answers.json
