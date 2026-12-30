#!/usr/bin/env bash
set -euo pipefail
runuser -u user -- bash /home/user/software/launch.sh
python3 - <<'PY'
import json
import urllib.request
from pathlib import Path

with urllib.request.urlopen('http://127.0.0.1:5001/workspace/pseudo_afw_vogtle', timeout=20) as response:
    assert response.status == 200
with urllib.request.urlopen('http://127.0.0.1:5001/api/label-sets', timeout=20) as response:
    labels = json.load(response)
    assert len(labels['classes']) == 51
    assert len(labels['actuators']) == 10
assert not list(Path('/home/user/output').iterdir())
print('Manual annotator ready; 51 classes, 10 actuators; output empty.')
PY
