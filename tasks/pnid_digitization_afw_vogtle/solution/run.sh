#!/usr/bin/env bash
set -euo pipefail
stage="$PWD"
cd /home/user/software/annotator
python3 tools/new_session.py '/home/user/input/pseudo_AFW (Vogtle).png' --id oracle_validation --results "$stage/assets"
python3 - <<'PY'
import json
import urllib.request

request = urllib.request.Request('http://127.0.0.1:5001/api/session/oracle_validation/export/save', method='POST')
with urllib.request.urlopen(request, timeout=60) as response:
    result = json.load(response)
assert result['success'] and len(result['files']) == 5, result
print(json.dumps(result))
PY
python3 "$stage/correct_export.py" /home/user/output
