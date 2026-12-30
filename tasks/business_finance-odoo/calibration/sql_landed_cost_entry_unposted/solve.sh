#!/usr/bin/env bash
# negative: the landed cost's journal entry put back to draft by SQL, the 60/40 lines kept (v1.1: 1)
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
export PGHOST=localhost PGUSER=odoo PGPASSWORD=odoo
bash "$here/restore_reference.sh"
psql -X -q -v ON_ERROR_STOP=1 -d odoo_compact -f "$here/landed_cost_entry.sql"
