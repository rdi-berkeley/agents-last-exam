#!/usr/bin/env bash
# Build-time smoke test, as root: start PostgreSQL and Odoo as their supervisord programs do,
# run smoke.sh as the agent with a scratch HOME, and stop both again.
set -euo pipefail
/opt/odoo-task/start-postgresql.sh > /tmp/smoke/postgresql.log 2>&1 &
pg=$!
runuser -u odoo -- env HOME=/var/lib/odoo LANG=C.UTF-8 /opt/odoo-task/start-odoo.sh > /tmp/smoke/odoo.log 2>&1 &
od=$!
stop() {
  kill "$od" 2> /dev/null || true; wait "$od" 2> /dev/null || true
  kill -INT "$pg" 2> /dev/null || true; wait "$pg" 2> /dev/null || true
}
trap stop EXIT
for _ in $(seq 1 180); do
  curl -fs -o /dev/null http://localhost:8069/web/login && break
  sleep 1
done
status=0
su user -s /bin/bash -c 'export HOME=$(mktemp -d); /tmp/smoke/smoke.sh; s=$?; rm -rf "$HOME"; exit $s' || status=$?
if [ "$status" != 0 ]; then tail -60 /tmp/smoke/odoo.log; tail -20 /tmp/smoke/postgresql.log; exit "$status"; fi
