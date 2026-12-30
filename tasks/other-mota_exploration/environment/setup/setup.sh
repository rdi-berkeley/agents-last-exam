#!/usr/bin/env bash
set -euo pipefail

receipt=/var/lib/mota-player/served.sha256
rm -f "$receipt"
nohup setsid setpriv --reuid=mota-player --regid=mota-player --clear-groups \
    /usr/local/bin/python -I /opt/mota-player/serve_player.py "$receipt" \
    </dev/null >/var/lib/mota-player/server.log 2>&1 &
server=$!
for attempt in $(seq 30); do
    kill -0 "$server" || break
    if (exec 3<>/dev/tcp/127.0.0.1/8095) 2>/dev/null; then
        exit 0
    fi
    sleep 1
done
echo 'Magic Tower player did not start' >&2
exit 1
