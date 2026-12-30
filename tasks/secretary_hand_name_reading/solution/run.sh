#!/usr/bin/env bash
set -euo pipefail
/opt/transcription/bin/python /opt/transcription/check_environment.py
test -w /home/user/output
cp assets/answers.json /home/user/output/answers.json
