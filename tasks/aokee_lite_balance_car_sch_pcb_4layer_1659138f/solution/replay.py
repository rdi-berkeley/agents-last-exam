import hashlib
import json
from pathlib import Path
import shutil


def replay(source, destination, manifest):
    for name, expected in manifest['files'].items():
        path = source / name
        if Path(name).name != name or path.is_symlink() or not path.is_file():
            raise RuntimeError(f'Invalid precomputed artifact: {name}')
        if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise RuntimeError(f'Precomputed native artifact identity changed: {name}')
    destination.mkdir(parents=True, exist_ok=True)
    for name in manifest['files']:
        shutil.copyfile(source / name, destination / name)


if __name__ == '__main__':
    manifest = json.loads(Path('assets/current-release-manifest.json').read_text())
    replay(Path('assets/current-release'), Path('/home/user/output'), manifest)
