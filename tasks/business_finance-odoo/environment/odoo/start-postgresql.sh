#!/usr/bin/env bash
# Started by supervisord as root: /run starts empty, so the socket directory is made here; then
# the server runs as postgres on the cluster built into the image.
set -euo pipefail
install -d -o postgres -g postgres -m 2775 /var/run/postgresql
exec setpriv --reuid=postgres --regid=postgres --init-groups --reset-env \
    /usr/lib/postgresql/16/bin/postgres -D /var/lib/postgresql/16/main \
    -c config_file=/etc/postgresql/16/main/postgresql.conf
