#!/usr/bin/env bash
set -euo pipefail
cp -R assets/submission/. /home/user/bimanual/output/submission/
mv /home/user/bimanual/output/submission/participant.py /home/user/bimanual/output/submission/original_participant.py
cp replay_participant.py /home/user/bimanual/output/submission/participant.py
cp -R assets/plans /home/user/bimanual/output/submission/certified_plans
