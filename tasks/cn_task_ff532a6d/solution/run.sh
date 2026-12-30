#!/usr/bin/env bash
set -euo pipefail
mkdir -p /home/user/submission
cp assets/reference/*.py /home/user/submission/
cp assets/reference/clock_certificate_notes.md /home/user/submission/
cp assets/README.md /home/user/submission/README.md
python3 -B /home/user/submission/replay.py --case-root /home/user/case --output-root /home/user/output
