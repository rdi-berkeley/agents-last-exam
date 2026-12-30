#!/usr/bin/env bash
set -euo pipefail
install -d -o user -g user /home/user/submission /home/user/controllers
cd /home/user/hvac
/opt/hvac-env/bin/python -c 'import sys; assert sys.version_info[:2] == (3, 11); sys.path.insert(0, "ale_benchmark"); import harness, run_evaluation; print("HVAC bytecode imports OK")'
