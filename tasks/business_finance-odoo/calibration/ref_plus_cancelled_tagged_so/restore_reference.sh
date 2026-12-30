#!/usr/bin/env bash
# The reference final state: odoo_compact recreated, as the agent's database role, from
# assets/reference.dump, a dump of the reference solution's database made on this image.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
export PGHOST=localhost PGUSER=odoo PGPASSWORD=odoo
psql -X -q -v ON_ERROR_STOP=1 -d postgres -c 'DROP DATABASE IF EXISTS odoo_compact WITH (FORCE)'
psql -X -q -v ON_ERROR_STOP=1 -d postgres -c 'CREATE DATABASE odoo_compact'
pg_restore --no-owner --no-privileges --exit-on-error -d odoo_compact "$here/assets/reference.dump"
echo "reference state restored"
