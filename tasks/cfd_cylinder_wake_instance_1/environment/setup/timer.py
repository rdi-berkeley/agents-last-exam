import json
import ctypes
import os
from pathlib import Path
import resource
import select
import sys
import time


def main():
    resource.setrlimit(resource.RLIMIT_AS, (64 * 1024**2, 64 * 1024**2))
    resource.setrlimit(resource.RLIMIT_CPU, (120, 120))
    resource.setrlimit(resource.RLIMIT_NPROC, (64, 64))
    destination = Path(sys.argv[1])
    started = time.time()
    monotonic_start = time.monotonic()
    clock_path = destination / "clock.json"
    descriptor = os.open(clock_path, os.O_CREAT | os.O_WRONLY, 0o600)
    library = ctypes.CDLL(None, use_errno=True)
    library.inotify_add_watch.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_uint32]
    notify = library.inotify_init1(os.O_NONBLOCK | os.O_CLOEXEC)
    if notify < 0 or library.inotify_add_watch(notify, os.fsencode(clock_path), 0x20) < 0:
        raise OSError(ctypes.get_errno(), "cannot monitor clock capture")
    try:
        while time.monotonic() - monotonic_start < 4800:
            elapsed = time.monotonic() - monotonic_start
            payload = json.dumps({"started": started, "elapsed_s": elapsed,
                                  "captured_at": started + elapsed}).encode().ljust(512, b" ")
            os.pwrite(descriptor, payload, 0)
            if select.select([notify], [], [], 0.2)[0]:
                break
    finally:
        os.close(descriptor)
        os.close(notify)


if __name__ == "__main__":
    main()
