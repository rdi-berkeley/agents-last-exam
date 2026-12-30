import ctypes
import os
from pathlib import Path
import sys


class Ruleset(ctypes.Structure):
    _fields_ = [("handled_access_fs", ctypes.c_uint64)]


class PathRule(ctypes.Structure):
    _pack_ = 1
    _fields_ = [("allowed_access", ctypes.c_uint64), ("parent_fd", ctypes.c_int)]


def isolate_temporary_directories(workspace):
    library = ctypes.CDLL(None, use_errno=True)
    library.unshare.argtypes = [ctypes.c_int]
    library.mount.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p,
                              ctypes.c_ulong, ctypes.c_char_p]
    if library.unshare(0x00020000) != 0:
        raise OSError(ctypes.get_errno(), "Cannot create private replay mount namespace")
    if library.mount(None, b"/", None, (1 << 14) | (1 << 18), None) != 0:
        raise OSError(ctypes.get_errno(), "Cannot make replay mounts recursively private")
    temporary_paths = ("/tmp", "/var/tmp", "/dev/shm")
    backing = Path(workspace) / ".temporary"
    backing.mkdir(mode=0o755)
    for index, destination in enumerate(temporary_paths):
        source = backing / str(index)
        source.mkdir()
        source.chmod(0o1777)
        if library.mount(os.fsencode(source), os.fsencode(destination), None, 1 << 12, None) != 0:
            raise OSError(ctypes.get_errno(), "Cannot map private replay temporary directory", destination)
    return temporary_paths


def restrict_filesystem(workspace, input_directory, code_directory, temporary_paths=()):
    library = ctypes.CDLL(None, use_errno=True)
    library.syscall.restype = ctypes.c_long
    version = library.syscall(444, 0, 0, 1)
    if version < 3:
        raise RuntimeError("Replay requires Landlock ABI >=3 for read/write/truncate isolation")
    handled = (1 << 15) - 1
    descriptor = library.syscall(444, ctypes.byref(Ruleset(handled)), ctypes.sizeof(Ruleset), 0)
    if descriptor < 0:
        raise OSError(ctypes.get_errno(), "Cannot create replay filesystem ruleset")
    read_execute = (1 << 0) | (1 << 2) | (1 << 3)
    paths = [(Path(path), read_execute) for path in
             ("/usr", "/bin", "/lib", "/lib64", "/etc", "/opt/hydrocel", "/opt/hydrocel-python", sys.base_prefix, "/proc", "/sys", str(input_directory))]
    paths.append((Path(workspace), handled))
    paths.append((Path(code_directory), handled))
    paths.extend((Path(path), handled) for path in temporary_paths)
    paths.extend((Path(path), (1 << 1) | (1 << 2)) for path in
                 ("/dev/null", "/dev/zero", "/dev/random", "/dev/urandom"))
    try:
        for path, access in paths:
            if not path.exists():
                continue
            if not path.is_dir():
                access &= ~((1 << 3) | (1 << 4) | (1 << 5) | (1 << 13))
            parent = os.open(path, os.O_PATH | os.O_CLOEXEC)
            try:
                rule = PathRule(access, parent)
                if library.syscall(445, descriptor, 1, ctypes.byref(rule), 0) < 0:
                    raise OSError(ctypes.get_errno(), "Cannot add replay filesystem rule", str(path))
            finally:
                os.close(parent)
        if library.prctl(38, 1, 0, 0, 0) != 0:
            raise OSError(ctypes.get_errno(), "Cannot set replay no_new_privs")
        if library.syscall(446, descriptor, 0) != 0:
            raise OSError(ctypes.get_errno(), "Cannot enforce replay filesystem ruleset")
    finally:
        os.close(descriptor)
