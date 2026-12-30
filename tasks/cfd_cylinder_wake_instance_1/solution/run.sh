#!/usr/bin/env bash
set -euo pipefail
/usr/bin/python3.12 complete_starter.py
tar -xzf assets/output.tar.gz -C /home/user/output --no-same-owner
/usr/bin/python3.12 complete_uncertainty.py --output /home/user/output --source assets/stage2_identifiability.json
