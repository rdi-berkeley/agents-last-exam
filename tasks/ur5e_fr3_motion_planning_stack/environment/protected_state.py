import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import tarfile


PROTECTED = {
    'workspace': ('ros2_ws',),
    'startup': ('.bashrc', '.profile', '.bash_profile'),
    'inputs': ('input',),
}


def file_digest(path):
    digest = hashlib.sha256()
    with path.open('rb') as source:
        for block in iter(lambda: source.read(1048576), b''):
            digest.update(block)
    return digest.hexdigest()


def entries(home, roots, maximum=20000):
    pending = [home / name for name in roots]
    count = 0
    while pending:
        path = pending.pop()
        count += 1
        if count > maximum:
            raise ValueError('Protected tree exceeds the baseline entry count')
        metadata = path.lstat()
        relative = path.relative_to(home).as_posix()
        if stat.S_ISDIR(metadata.st_mode):
            yield relative, {'kind': 'directory'}
            with os.scandir(path) as children:
                for child in children:
                    pending.append(Path(child.path))
                    if len(pending) + count > maximum:
                        raise ValueError('Protected tree exceeds the baseline entry count')
        elif stat.S_ISREG(metadata.st_mode):
            yield relative, {'kind': 'file', 'size': metadata.st_size, 'executable': metadata.st_mode & 0o111}
        else:
            yield relative, {'kind': 'other'}


def record_baseline(home, destination):
    destination.mkdir(parents=True, exist_ok=True)
    baseline = {}
    with tarfile.open(destination / 'pristine.tar', 'w') as archive:
        for group, roots in PROTECTED.items():
            baseline[group] = {}
            for relative, metadata in entries(home, roots):
                if metadata['kind'] == 'file':
                    metadata['sha256'] = file_digest(home / relative)
                elif metadata['kind'] != 'directory':
                    raise ValueError(f'Non-regular initial protected path: {relative}')
                baseline[group][relative] = metadata
            for relative in roots:
                archive.add(home / relative, arcname=relative)
    (destination / 'baseline.json').write_text(json.dumps(baseline, sort_keys=True))
    return baseline


def restore_state(home, destination):
    for roots in PROTECTED.values():
        for relative in roots:
            path = home / relative
            if path.is_symlink() or path.is_file():
                path.unlink()
            elif path.exists():
                shutil.rmtree(path)
    with tarfile.open(destination / 'pristine.tar') as archive:
        archive.extractall(home)
