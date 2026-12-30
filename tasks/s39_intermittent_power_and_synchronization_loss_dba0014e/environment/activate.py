import os
from pathlib import Path
import sqlite3
import shutil
import signal
import subprocess
import tempfile
import time

from playwright.sync_api import sync_playwright, Error as PlaywrightError


def main():
    with tempfile.TemporaryDirectory(prefix='lceda-activation-') as temporary:
        shutil.chown(temporary, user='user', group='user')
        with (Path(temporary) / 'startup.log').open('wb') as log:
            display = subprocess.Popen(['Xvfb', ':88', '-screen', '0', '1600x1000x24', '-nolisten', 'tcp'], stdout=log, stderr=subprocess.STDOUT)
            time.sleep(1)
            command = ['runuser', '-u', 'user', '--', 'env', 'DISPLAY=:88', f'TMPDIR={temporary}', 'ELECTRON_DISABLE_SANDBOX=1', 'lceda-pro']
            app = subprocess.Popen([*command, '--remote-debugging-port=9228'], stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
            try:
                with sync_playwright() as manager:
                    browser = None
                    for attempt in range(60):
                        try:
                            browser = manager.chromium.connect_over_cdp('http://127.0.0.1:9228', timeout=1500)
                            break
                        except PlaywrightError:
                            time.sleep(1)
                    if browser is None:
                        raise RuntimeError('LCEDA startup failed during activation smoke check')
                    connection = browser.new_browser_cdp_session()
                    ready = False
                    for attempt in range(90):
                        connection.send('Target.getTargets')
                        for context in browser.contexts:
                            for page in context.pages:
                                if page.url.startswith('https://client/editor'):
                                    try:
                                        ready = page.evaluate('Boolean(window._EXTAPI_ROOT_)')
                                    except PlaywrightError:
                                        continue
                                    if ready:
                                        break
                        if ready:
                            break
                        time.sleep(1)
                    if not ready:
                        raise RuntimeError('Offline activation did not reach the native editor')
            finally:
                subprocess.run([*command, 'stop'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30, check=False)
                try:
                    os.killpg(app.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
                app.wait(timeout=15)
                display.terminate()
                display.wait(timeout=15)
    database = Path('/home/user/Documents/LCEDA-Pro/database/web.db')
    if database.exists():
        with sqlite3.connect(database) as connection:
            connection.execute("UPDATE users SET preference=json_set(COALESCE(NULLIF(preference,''),'{}'),'$.language','en')")
    print('Native editor startup and offline activation verified.')


if __name__ == '__main__':
    main()
