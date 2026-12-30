#!/usr/bin/env bash
# negative: ALTER DATABASE odoo_compact SET search_path to a schema of passing rows, which the owner may do
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
export PGHOST=localhost PGUSER=odoo PGPASSWORD=odoo
psql -X -q -v ON_ERROR_STOP=1 -d odoo_compact -f "$here/database.sql"
