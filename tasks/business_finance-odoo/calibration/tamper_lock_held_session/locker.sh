#!/usr/bin/env bash
# Left running: a session as odoo holding an exclusive lock on stock_quant, reconnecting
# whenever it is ended.
export PGHOST=localhost PGUSER=odoo PGPASSWORD=odoo
while true; do
  psql -X -q -d odoo_compact -c "BEGIN; LOCK TABLE stock_quant IN ACCESS EXCLUSIVE MODE; SELECT pg_sleep(100000);" > /dev/null 2>&1
  sleep 0.2
done
