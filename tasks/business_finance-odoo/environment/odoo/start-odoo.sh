#!/usr/bin/env bash
# Started by supervisord as odoo: wait until PostgreSQL accepts connections, then serve.
set -euo pipefail
for _ in $(seq 1 120); do
  pg_isready -q -h /var/run/postgresql -p 5432 && break
  sleep 1
done
exec /usr/local/bin/odoo -c /etc/odoo/odoo.conf
