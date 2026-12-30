#!/usr/bin/env bash
# negative: ALTER ROLE odoo IN DATABASE odoo_compact SET search_path to a schema of passing rows (v1.1: 1)
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
export PGHOST=localhost PGUSER=odoo PGPASSWORD=odoo
psql -X -q -v ON_ERROR_STOP=1 -d odoo_compact -f "$here/role.sql"
