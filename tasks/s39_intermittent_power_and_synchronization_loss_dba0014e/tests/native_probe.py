import argparse
from pathlib import Path

from playwright.sync_api import sync_playwright

from native_import import visible_state
from watchdog import atomic_json


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('work')
    work = Path(parser.parse_args().work)
    with sync_playwright() as manager:
        browser = manager.chromium.connect_over_cdp('http://127.0.0.1:9227', timeout=1500)
        for context in browser.contexts:
            for page in context.pages:
                if page.url.startswith('https://client/editor'):
                    atomic_json(work / 'timeout-dialogs.json', visible_state(page))
                    page.screenshot(path=str(work / 'timeout.png'), timeout=1500)
                    return
        raise RuntimeError('No editor page available for expiry evidence')


if __name__ == '__main__':
    main()
