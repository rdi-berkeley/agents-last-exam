import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time


def main():
    evidence = Path(sys.argv[1])
    help_result = subprocess.run(['itksnap', '--help'], capture_output=True, text=True, timeout=30)
    help_text = help_result.stdout + help_result.stderr
    if help_result.returncode < 0 or help_result.returncode in (126, 127) or 'command line usage' not in help_text.lower():
        raise RuntimeError(f'PATH help entry did not print native usage: {help_result.returncode}: {help_text[:1500]}')
    with tempfile.TemporaryFile() as log:
        process = subprocess.Popen(['itksnap', '-w', '/home/user/input/start.itksnap'],
                                   stdout=log, stderr=log, start_new_session=True)
        try:
            deadline = time.monotonic() + 45
            titles = []
            while time.monotonic() < deadline and process.poll() is None:
                search = subprocess.run(['xdotool', 'search', '--onlyvisible', '--name', 'ITK-SNAP'],
                                        capture_output=True, text=True, timeout=5)
                if search.returncode not in (0, 1):
                    raise RuntimeError(search.stderr)
                if search.returncode == 0:
                    titles = [subprocess.check_output(['xdotool', 'getwindowname', window],
                              text=True, timeout=5).strip() for window in search.stdout.split()]
                    if any('start.itksnap' in title or 'mri' in title.lower() for title in titles):
                        break
                time.sleep(.25)
            else:
                log.seek(0)
                raise RuntimeError(f'PATH GUI did not open the workspace: {titles}: {log.read().decode(errors="replace")}')
            result = {'path_entry': 'itksnap', 'help_returncode': help_result.returncode, 'help_usage_printed': True,
                      'workspace': '/home/user/input/start.itksnap', 'visible_window_titles': titles,
                      'gui_opened': True}
            evidence.write_text(json.dumps(result, indent=2))
            print(json.dumps(result), flush=True)
        finally:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGTERM)
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait(timeout=5)


if __name__ == '__main__':
    main()
