import json
from pathlib import Path
import time

from playwright.sync_api import Error as PlaywrightError


STARTUP_ATTEMPTS = 3
ATTEMPT_SECONDS = 60


class NativeStartupUnavailable(RuntimeError):
    pass


def connect_editor(manager, restart, process_status, work, *, deadline=None):
    started = time.monotonic()
    events = []
    last_error = None

    def record(state, attempt, **details):
        events.append({'state': state, 'attempt': attempt,
                       'seconds': round(time.monotonic() - started, 3), **details})

    try:
        for attempt in range(1, STARTUP_ATTEMPTS + 1):
            if deadline is not None and time.monotonic() >= deadline:
                break
            restart()
            record('launched', attempt)
            attempt_deadline = min(time.monotonic() + ATTEMPT_SECONDS, deadline if deadline is not None else float('inf'))
            browser = None
            connection = None
            while time.monotonic() < attempt_deadline:
                polled = time.monotonic()
                try:
                    if browser is None:
                        remaining_ms = max(1, int((attempt_deadline - time.monotonic()) * 1000))
                        browser = manager.chromium.connect_over_cdp(
                            'http://127.0.0.1:9227', timeout=min(2000, remaining_ms))
                        connection = browser.new_browser_cdp_session()
                        record('connected', attempt)
                    connection.send('Target.getTargets')
                    for context in browser.contexts:
                        for page in context.pages:
                            if page.url.startswith('https://client/editor'):
                                remaining_ms = max(1, int((attempt_deadline - time.monotonic()) * 1000))
                                ready = page.wait_for_function(
                                    'Boolean(window._EXTAPI_ROOT_)', timeout=min(1000, remaining_ms))
                                ready.dispose()
                                record('ready', attempt)
                                return browser, page
                except PlaywrightError as error:
                    last_error = error
                    if browser is not None:
                        record('disconnected_or_not_ready', attempt)
                    browser = None
                    connection = None
                    status = process_status()
                    if status is not None:
                        record('process_exited', attempt, returncode=status)
                        break
                delay = min(1 - (time.monotonic() - polled), attempt_deadline - time.monotonic())
                if delay > 0:
                    time.sleep(delay)
            record('attempt_unavailable', attempt)
        raise NativeStartupUnavailable('Native editor unavailable after bounded startup recovery') from last_error
    finally:
        Path(work, 'startup-events.json').write_text(json.dumps(events, indent=2), encoding='utf-8')
