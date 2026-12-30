#!/usr/bin/env bash
set -euo pipefail
runuser -u user -- bash -lc '/usr/bin/python3.12 -c '\''import json, sys, numpy, scipy, yaml; assert sys.version_info[:2] == (3, 12); print(json.dumps({"python": sys.executable, "numpy": numpy.__version__, "scipy": scipy.__version__, "yaml": yaml.__version__, "shell": "bash -lc", "user": "user"}))'\'''
