from html import unescape
from urllib.parse import urlsplit


def workspace_ready(tabs):
    for tab in tabs:
        if tab.get('type') != 'page' or unescape(tab.get('title', '')) != 'P&ID Workspace':
            continue
        location = urlsplit(tab.get('url', ''))
        if (
            location.scheme == 'http'
            and location.hostname in ('localhost', '127.0.0.1')
            and location.port == 5001
            and location.path == '/workspace/pseudo_scs_apr1400'
        ):
            return True
    return False
