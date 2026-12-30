#!/usr/bin/env bash
# Opens Magic Tower (input/mota-24.swf) in Ruffle 0.2.0, the Flash player, in Firefox.
set -euo pipefail
URL=http://127.0.0.1:8095/index.html

curl -fsS --max-time 3 "$URL" > /dev/null || { echo "the game page's server is not answering on $URL" >&2; exit 1; }

exec firefox --new-window "$URL"
