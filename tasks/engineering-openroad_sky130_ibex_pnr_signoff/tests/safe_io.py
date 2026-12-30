"""Read files without following links: every path component is opened with O_NOFOLLOW.

Used for the submitted artifacts and for the rebuilt flow trees, which the unprivileged flow
account wrote. A link, a FIFO or another non-regular file anywhere on the path reads as absent.
"""

from __future__ import annotations

import hashlib
import os
import stat
from pathlib import Path

_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_FILE_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC


def _open_parent(path: Path) -> tuple[int, str] | None:
    parts = path.parts
    if not path.is_absolute() or len(parts) < 2:
        raise ValueError(f"absolute file path required: {path}")
    try:
        fd = os.open("/", _DIR_FLAGS)
    except OSError:
        return None
    for part in parts[1:-1]:
        try:
            nxt = os.open(part, _DIR_FLAGS, dir_fd=fd)
        except OSError:
            os.close(fd)
            return None
        os.close(fd)
        fd = nxt
    return fd, parts[-1]


def _open_regular(path: Path) -> int | None:
    opened = _open_parent(path)
    if opened is None:
        return None
    dir_fd, name = opened
    try:
        fd = os.open(name, _FILE_FLAGS, dir_fd=dir_fd)
    except OSError:
        return None
    finally:
        os.close(dir_fd)
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        return None
    return fd


def is_regular(path: Path) -> bool:
    fd = _open_regular(path)
    if fd is None:
        return False
    os.close(fd)
    return True


def is_dir(path: Path) -> bool:
    opened = _open_parent(path)
    if opened is None:
        return False
    dir_fd, name = opened
    try:
        fd = os.open(name, _DIR_FLAGS, dir_fd=dir_fd)
    except OSError:
        return False
    finally:
        os.close(dir_fd)
    os.close(fd)
    return True


def read_bytes(path: Path, limit: int, *, head: bool = False) -> bytes | None:
    """The file's bytes; None when absent, not regular, or over `limit` (unless `head`)."""
    fd = _open_regular(path)
    if fd is None:
        return None
    try:
        size = os.fstat(fd).st_size
        if size > limit and not head:
            return None
        chunks = []
        remaining = min(size, limit)
        while remaining > 0:
            chunk = os.read(fd, min(remaining, 1 << 20))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        return b"".join(chunks)
    finally:
        os.close(fd)


def read_text(path: Path, limit: int, *, head: bool = False) -> str:
    """Decoded text, or "" when the file cannot be read (as v1.1's _read treated a missing file)."""
    data = read_bytes(path, limit, head=head)
    return "" if data is None else data.decode("utf-8", errors="replace")


def sha256(path: Path) -> str | None:
    fd = _open_regular(path)
    if fd is None:
        return None
    digest = hashlib.sha256()
    try:
        while chunk := os.read(fd, 1 << 20):
            digest.update(chunk)
    finally:
        os.close(fd)
    return digest.hexdigest()


def regular_files(directory: Path, limit: int = 10000) -> list[str]:
    """Names of the regular files directly in `directory` (no links), or [] if it is not one."""
    opened = _open_parent(directory)
    if opened is None:
        return []
    dir_fd, name = opened
    try:
        fd = os.open(name, _DIR_FLAGS, dir_fd=dir_fd)
    except OSError:
        return []
    finally:
        os.close(dir_fd)
    names = []
    try:
        with os.scandir(fd) as entries:
            for entry in entries:
                if entry.is_file(follow_symlinks=False):
                    names.append(entry.name)
                    if len(names) >= limit:
                        break
    finally:
        os.close(fd)
    return sorted(names)
