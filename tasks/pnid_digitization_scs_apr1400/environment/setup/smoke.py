import json
import os
from pathlib import Path
import subprocess
from time import sleep
from urllib.request import urlopen

from browser_ready import workspace_ready


def get(path):
    with urlopen('http://127.0.0.1:5001' + path, timeout=15) as response:
        assert response.status == 200
        return response.read()


workspace = get('/workspace/pseudo_scs_apr1400').decode()
assert 'fabric' in workspace.lower()
labels = json.loads(get('/api/label-sets'))
assert len(labels['classes']) == 51
assert len(labels['actuators']) == 10
for endpoint in ('masks', 'classification', 'text', 'lines', 'export/graph', 'image/info'):
    json.loads(get('/api/session/pseudo_scs_apr1400/' + endpoint))
session = Path('/home/user/software/sessions/pseudo_scs_apr1400')
assert json.loads((session / 'pseudo_SCS_APR1400_symbols.json').read_text())['masks_info'] == []
assert not list(Path('/home/user/output').iterdir())
for attempt in range(30):
    try:
        with urlopen('http://127.0.0.1:9222/json/list', timeout=3) as response:
            tabs = json.load(response)
        if workspace_ready(tabs):
            break
    except OSError:
        pass
    sleep(1)
else:
    print('Chrome tabs:', tabs if 'tabs' in globals() else 'debug endpoint unavailable', flush=True)
    print('Stage display:', os.environ.get('DISPLAY'), flush=True)
    print('X sockets:', [str(path) for path in Path('/tmp/.X11-unix').glob('X*')], flush=True)
    print(Path('/home/user/software/chrome.log').read_text(errors='replace')[-12000:], flush=True)
    print(Path('/home/user/software/annotator.log').read_text(errors='replace')[-12000:], flush=True)
    subprocess.run(['xwininfo', '-root', '-tree', '-display', ':1'], check=True)
    subprocess.run(['ps', '-u', 'user', '-o', 'pid,ppid,args'], check=True)
    raise RuntimeError('Chrome did not load the local workspace; inspect /home/user/software/chrome.log')
print('Manual Annotator: Chrome workspace, labels, five layers, original image and empty output verified.')
