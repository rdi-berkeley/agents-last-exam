"""Serve the local Flash player page on 127.0.0.1:8095: Ruffle 0.2.0 (web, self-hosted) and the game.

A browser does not run Ruffle's WebAssembly from a file:// page, so the page is served over HTTP
from this machine. Serve the checked bytes and record their digest after a complete GET.
Only the player service can write the episode receipt. This is not capture attestation.
"""

import functools
import hashlib
import http.server
from pathlib import Path
import sys

ROOT = "/opt/mota-player"
PORT = 8095
GAME = Path(ROOT) / 'input/mota-24.swf'
BUILD = '40926f44642f8b810caec67a80ac371080f34b7064fdf86a5dc1b4bd66101896'


def load_game(path):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != BUILD:
        raise ValueError('Unrecognized Magic Tower build')
    return data


class Handler(http.server.SimpleHTTPRequestHandler):
    extensions_map = {**http.server.SimpleHTTPRequestHandler.extensions_map,
                      ".wasm": "application/wasm", ".swf": "application/x-shockwave-flash"}

    def do_GET(self):
        if Path(self.translate_path(self.path)) != GAME:
            return super().do_GET()
        self.send_response(200)
        self.send_header('Content-Type', self.extensions_map['.swf'])
        self.send_header('Content-Length', str(len(self.server.game)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(self.server.game)
        if not self.server.receipt.exists():
            self.server.receipt.write_text(BUILD + '\n', encoding='ascii')

    def log_message(self, fmt, *args):  # one line per request, into the server's own log
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))


def main() -> int:
    game = load_game(GAME)
    http.server.ThreadingHTTPServer.allow_reuse_address = True
    server = http.server.ThreadingHTTPServer(
        ("127.0.0.1", PORT), functools.partial(Handler, directory=ROOT))
    server.game = game
    server.receipt = Path(sys.argv[1])
    server.serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
