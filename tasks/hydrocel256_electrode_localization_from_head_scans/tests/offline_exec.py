import ctypes
import errno
import os
import pwd
import sys

from filesystem import isolate_temporary_directories, restrict_filesystem

class ArgumentComparison(ctypes.Structure):
    _fields_ = [("argument", ctypes.c_uint), ("operation", ctypes.c_int), ("first", ctypes.c_uint64), ("second", ctypes.c_uint64)]


def restrict_network():
    library = ctypes.CDLL("libseccomp.so.2", use_errno=True)
    library.seccomp_init.argtypes = [ctypes.c_uint32]
    library.seccomp_init.restype = ctypes.c_void_p
    library.seccomp_syscall_resolve_name.argtypes = [ctypes.c_char_p]
    library.seccomp_syscall_resolve_name.restype = ctypes.c_int
    library.seccomp_rule_add_array.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int, ctypes.c_uint, ctypes.POINTER(ArgumentComparison)]
    library.seccomp_rule_add_array.restype = ctypes.c_int
    library.seccomp_load.argtypes = [ctypes.c_void_p]
    library.seccomp_load.restype = ctypes.c_int
    library.seccomp_release.argtypes = [ctypes.c_void_p]
    context = library.seccomp_init(0x7FFF0000)
    if not context:
        raise RuntimeError("Cannot create replay network filter")
    try:
        comparison = ArgumentComparison(0, 1, 1, 0)
        syscall = library.seccomp_syscall_resolve_name(b"socket")
        status = library.seccomp_rule_add_array(context, 0x00050000 | errno.EPERM, syscall, 1, ctypes.byref(comparison))
        if status < 0 or library.seccomp_load(context) < 0:
            raise RuntimeError("Cannot install replay network filter")
    finally:
        library.seccomp_release(context)


if __name__ == "__main__":
    temporary_paths = isolate_temporary_directories(sys.argv[1])
    account = pwd.getpwnam("nobody")
    os.setgroups([])
    os.setgid(account.pw_gid)
    os.setuid(account.pw_uid)
    restrict_network()
    restrict_filesystem(sys.argv[1], sys.argv[2], sys.argv[3], temporary_paths)
    os.execvp(sys.argv[4], sys.argv[4:])
