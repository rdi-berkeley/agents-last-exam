import os
import resource
import signal
import sys
from pathlib import Path

import slicer

sys.path.insert(0, str(Path(__file__).resolve().parent))
import native


def main():
    mode = os.environ["NATIVE_FAILURE_PROBE"]
    if mode == "read":
        original_loader = slicer.util.loadSegmentation

        def unavailable_file(filename):
            missing = Path(slicer.app.temporaryPath) / "unavailable-after-screening.seg.nrrd"
            return original_loader(str(missing))

        slicer.util.loadSegmentation = unavailable_file
    elif mode == "extract":
        original_loader = slicer.util.loadScene

        def unavailable_directory(filename):
            original_limit = resource.getrlimit(resource.RLIMIT_FSIZE)
            original_handler = signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
            try:
                resource.setrlimit(resource.RLIMIT_FSIZE, (0, original_limit[1]))
                return original_loader(filename)
            finally:
                resource.setrlimit(resource.RLIMIT_FSIZE, original_limit)
                signal.signal(signal.SIGXFSZ, original_handler)

        slicer.util.loadScene = unavailable_directory
    else:
        raise ValueError("Unknown evaluator-owned failure probe: " + mode)
    native.main()


if __name__ == "__main__":
    main()
