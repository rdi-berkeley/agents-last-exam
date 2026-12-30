"""Deny IPv4/IPv6 sockets for the offline x86-64 Scribus process tree."""

import ctypes
import errno
import os
import platform
import sys


class SocketFilter(ctypes.Structure):
    _fields_ = [('code', ctypes.c_ushort), ('jump_true', ctypes.c_ubyte),
                ('jump_false', ctypes.c_ubyte), ('value', ctypes.c_uint32)]


class FilterProgram(ctypes.Structure):
    _fields_ = [('length', ctypes.c_ushort), ('filters', ctypes.POINTER(SocketFilter))]


def block_internet_sockets():
    if platform.machine() != 'x86_64':
        raise RuntimeError('The pinned native workstation requires x86-64')
    instructions = (SocketFilter * 7)(
        SocketFilter(0x20, 0, 0, 0),
        SocketFilter(0x15, 0, 4, 41),
        SocketFilter(0x20, 0, 0, 16),
        SocketFilter(0x15, 1, 0, 2),
        SocketFilter(0x15, 0, 1, 10),
        SocketFilter(0x06, 0, 0, 0x00050000 | errno.EPERM),
        SocketFilter(0x06, 0, 0, 0x7FFF0000),
    )
    program = FilterProgram(len(instructions), instructions)
    library = ctypes.CDLL(None, use_errno=True)
    if library.prctl(38, 1, 0, 0, 0) or library.prctl(22, 2, ctypes.byref(program), 0, 0):
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code))


def main():
    block_internet_sockets()
    os.execvp(sys.argv[1], sys.argv[1:])


if __name__ == '__main__':
    main()
