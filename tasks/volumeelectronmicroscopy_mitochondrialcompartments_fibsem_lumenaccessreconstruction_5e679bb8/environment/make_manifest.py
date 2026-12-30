import hashlib
import json
from pathlib import Path

workspace = Path('/home/user/workspace')
files = {}
for directory in ('input', 'helper'):
    for path in sorted((workspace / directory).glob('*')):
        if path.is_file():
            with path.open('rb') as stream:
                digest = hashlib.file_digest(stream, 'sha256').hexdigest()
            files[str(path.relative_to(workspace))] = {'bytes': path.stat().st_size, 'sha256': digest}
for path in sorted(workspace.glob('*.txt')):
    with path.open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    files[path.name] = {'bytes': path.stat().st_size, 'sha256': digest}
(workspace / 'package_manifest.json').write_text(json.dumps({
    'task_id': 'VEM-SEG-032', 'revision': 'v1', 'case': 'jrc_cos7-1b/crop255/window03',
    'platform_adaptation': 'Linux; original four legal input files unchanged', 'files': files,
}, indent=2) + '\n')
