import os
from pathlib import Path
import shutil
import stat
import sys
import tarfile
import tempfile

PACK_PART_BYTES = 32 * 1024 * 1024


def materialize(root):
    root = Path(root).resolve(strict=True)
    for directory, subdirectories, filenames in os.walk(root, followlinks=False):
        parent = Path(directory)
        for name in list(subdirectories) + filenames:
            path = parent / name
            metadata = path.lstat()
            if path.is_symlink():
                target = path.resolve(strict=True)
                if target.is_dir():
                    if target == root or target in path.parents:
                        raise ValueError(f'Recursive directory link: {path}')
                    temporary = Path(tempfile.mkdtemp(prefix='.materialize-', dir=parent))
                    temporary.rmdir()
                    shutil.copytree(target, temporary, symlinks=False)
                    path.unlink()
                    temporary.rename(path)
                else:
                    descriptor, temporary = tempfile.mkstemp(prefix='.materialize-', dir=parent)
                    os.close(descriptor)
                    shutil.copy2(target, temporary)
                    os.replace(temporary, path)
            elif stat.S_ISREG(metadata.st_mode) and metadata.st_nlink > 1:
                descriptor, temporary = tempfile.mkstemp(prefix='.materialize-', dir=parent)
                os.close(descriptor)
                shutil.copy2(path, temporary)
                os.replace(temporary, path)
            elif not (path.is_dir() or path.is_file()):
                raise ValueError(f'Not a regular deliverable: {path}')


def pack(root):
    root = Path(root).resolve(strict=True)
    materialize(root)
    original_paths = sorted(root.iterdir())
    with tempfile.TemporaryDirectory(prefix='.handoff-', dir=root) as temporary:
        temporary = Path(temporary)
        archive_path = temporary / 'project.tar.gz'
        with tarfile.open(archive_path, 'w:gz', compresslevel=1, dereference=True) as archive:
            for path in original_paths:
                archive.add(path, arcname=path.name)
        backup = temporary / 'original'
        backup.mkdir()
        moved_paths = []
        generated_paths = []
        try:
            for path in original_paths:
                path.rename(backup / path.name)
                moved_paths.append(path)
            if archive_path.stat().st_size <= PACK_PART_BYTES:
                destination = root / 'project.tar.gz'
                generated_paths.append(destination)
                archive_path.replace(destination)
            else:
                with archive_path.open('rb') as source:
                    index = 0
                    while True:
                        block = source.read(PACK_PART_BYTES)
                        if not block:
                            break
                        destination = root / f'project.tar.gz.part-{index:05d}'
                        generated_paths.append(destination)
                        destination.write_bytes(block)
                        index += 1
        except BaseException:
            for path in generated_paths:
                path.unlink(missing_ok=True)
            for path in reversed(moved_paths):
                (backup / path.name).rename(path)
            raise


if __name__ == '__main__':
    arguments = sys.argv[1:]
    packed = '--pack' in arguments
    arguments = [value for value in arguments if value != '--pack']
    (pack if packed else materialize)(arguments[0] if arguments else '/home/user/output')
