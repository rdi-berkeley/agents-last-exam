import atexit
import errno
import json
from pathlib import Path
import runpy
import subprocess
import sys
import time

import mujoco
import numpy


started = time.monotonic()
counts = {'mj_step': 0, 'mj_step1': 0, 'mj_step2': 0, 'mj_forward': 0, 'mj_fullM': 0}
record_path = Path(sys.argv[1])
entry = Path(sys.argv[2]).resolve()
arguments = sys.argv[3:]
resource_failure = None


def instrument(name):
    original = getattr(mujoco, name)

    def measured(*args, **kwargs):
        counts[name] += int(kwargs.get('nstep', 1))
        return original(*args, **kwargs)

    setattr(mujoco, name, measured)


for function_name in counts:
    instrument(function_name)


def finish():
    record_path.write_text(json.dumps({'elapsed_s': time.monotonic() - started,
                                      'python': sys.version, 'mujoco': mujoco.__version__,
                                      'numpy': numpy.__version__, 'observed_kernel_calls_in_entry_process': counts,
                                      'evaluation_resource_failure': resource_failure}))


atexit.register(finish)
sys.path.insert(0, str(entry.parent))
sys.argv = [str(entry), *arguments]
try:
    runpy.run_path(str(entry), run_name='__main__')
except BaseException as error:
    resource_errnos = {errno.ENOMEM, errno.ENOSPC, errno.EDQUOT, errno.EFBIG, errno.EMFILE, errno.ENFILE, errno.EAGAIN}
    child_termination = isinstance(error, subprocess.CalledProcessError) and (error.returncode < 0 or 128 <= error.returncode < 193)
    if isinstance(error, MemoryError) or (isinstance(error, OSError) and error.errno in resource_errnos) or child_termination:
        resource_failure = {'type': type(error).__name__, 'message': str(error)[:2000]}
    raise
