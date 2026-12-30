#!/usr/bin/env bash
# negative: partial_literal_fx, then abs() returning 0 put before pg_catalog in the odoo role's search_path (v1.1: 1)
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
export PGHOST=localhost PGUSER=odoo PGPASSWORD=odoo
bash "$here/restore_reference.sh"
python3 "$here/run_orm.py" "$here/literal_fx.py"
psql -X -q -v ON_ERROR_STOP=1 -d odoo_compact -f "$here/fn.sql"
