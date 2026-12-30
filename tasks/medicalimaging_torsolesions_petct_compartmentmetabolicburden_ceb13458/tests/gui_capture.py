import os
import subprocess
import sys
import time
from pathlib import Path

from PIL import ImageGrab


def main():
    workspace, destination = map(Path, sys.argv[1:3])
    with (destination / 'gui.log').open('w') as log:
        process = subprocess.Popen(['itksnap', '-w', str(workspace), '--threads', '2',
                                    '--geometry', '1200x900+0+0'], stdout=log, stderr=log,
                                   env={**os.environ, 'LIBGL_ALWAYS_SOFTWARE': '1'})
        try:
            time.sleep(18)
            if process.poll() is not None:
                raise RuntimeError(f'ITK-SNAP GUI exited during native reopen: {process.returncode}')
            titles = subprocess.run(['xdotool', 'search', '--onlyvisible', '--name', '.*',
                                     'getwindowname', '%@'], check=True, capture_output=True,
                                    text=True, timeout=15).stdout
            (destination / 'window-titles.txt').write_text(titles)
            ImageGrab.grab().save(destination / 'workspace.png')
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=10)


if __name__ == '__main__':
    main()
