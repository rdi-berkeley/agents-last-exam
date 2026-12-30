#!/usr/bin/env bash
set -euo pipefail
runuser -u user -- python3 /home/user/software/annotator/tools/new_session.py \
  '/home/user/input/pseudo_AFW_(DAVIS-BESSE) AFW system Reliability Analysis_Final Report_p5.png' \
  --id pseudo_afw_davis_besse_afw_system_reliab
runuser -u user -- bash -c 'cd /home/user/software/annotator; nohup python3 app.py > /home/user/software/annotator.log 2>&1 < /dev/null &'
python3 - <<'PY'
import time
import urllib.error
import urllib.request

address = 'http://localhost:5001/workspace/pseudo_afw_davis_besse_afw_system_reliab'
for attempt in range(60):
    try:
        with urllib.request.urlopen(address, timeout=2) as response:
            assert response.status == 200
        break
    except urllib.error.URLError:
        time.sleep(1)
else:
    raise RuntimeError('Annotator did not become ready')
PY
