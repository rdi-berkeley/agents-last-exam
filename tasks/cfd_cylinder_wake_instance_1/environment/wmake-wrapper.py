#!/usr/bin/python3.12
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


TOOLS = Path('/opt/openfoam12/wmake')


def build_root(tool, arguments, current):
    remaining = list(arguments)
    recursive = False
    while remaining:
        option = remaining[0]
        if option in ('-h', '-help'):
            return None
        if tool == 'wmakeLnInclude':
            if option in ('-u', '-update', '-s', '-silent'):
                remaining.pop(0)
                continue
            if option.startswith('-'):
                return None
            break
        if option == '--':
            remaining.pop(0)
            break
        if option in ('-a', '-all', 'all', '-q', '-queue', 'queue', '-update'):
            recursive = True
        elif option == '-j':
            if len(remaining) > 1 and remaining[1].isdigit() and int(remaining[1]) > 0:
                remaining.pop(0)
        elif not (option in ('-s', '-silent', '-k', '-non-stop', '-no-scheduler')
                  or option.startswith('-j')):
            if option.startswith('-'):
                return None
            break
        remaining.pop(0)
    if tool == 'wmakeLnInclude':
        if len(remaining) != 1:
            return None
        root = current / remaining[0]
        while root.name == 'lnInclude':
            root = root.parent
        return root.resolve() if root.is_dir() else None
    root = current
    if remaining and (current / remaining[0]).is_dir():
        root = current / remaining[0]
    if len(remaining) > 1:
        root = current / remaining[1]
    if not root.is_dir():
        return None
    root = root.resolve()
    if recursive:
        return root
    make_directory = remaining[2] if len(remaining) > 2 else 'Make'
    for parent in (root, *root.parents):
        if (parent / make_directory / 'files').is_file():
            return parent
    return None


def include_directories(root):
    for directory, children, _ in os.walk(root):
        if 'lnInclude' in children:
            children.remove('lnInclude')
            yield Path(directory) / 'lnInclude'


def refresh_includes(root):
    for include in include_directories(root):
        if include.is_symlink():
            include.unlink()
        else:
            shutil.rmtree(include)
        result = subprocess.run([str(TOOLS / 'wmakeLnInclude'), '-silent', str(include.parent)])
        if result.returncode:
            return result.returncode
    return 0


def materialize_links(root):
    for directory, children, files in os.walk(root):
        for name in children + files:
            link = Path(directory) / name
            if not link.is_symlink():
                continue
            target = link.resolve(strict=True)
            if not target.is_file():
                raise OSError(f'Cannot materialize non-file build link: {link}')
            descriptor, temporary = tempfile.mkstemp(prefix='.cwb-include-', dir=link.parent)
            os.close(descriptor)
            try:
                shutil.copy2(target, temporary)
                os.replace(temporary, link)
            finally:
                if os.path.exists(temporary):
                    os.unlink(temporary)


def run(tool, arguments):
    root = build_root(tool, arguments, Path.cwd())
    if root and root.is_relative_to(TOOLS.parent):
        root = None
    status = 1
    try:
        status = refresh_includes(root) if root else 0
        if status == 0:
            status = subprocess.run([str(TOOLS / tool), *arguments]).returncode
    finally:
        if root:
            try:
                materialize_links(root)
            except (OSError, RuntimeError) as error:
                print(f'{tool}: build-link materialization failed: {error}', file=sys.stderr)
                status = status or 1
    return status if status >= 0 else 128 - status


if __name__ == '__main__':
    raise SystemExit(run(Path(sys.argv[0]).name, sys.argv[1:]))
