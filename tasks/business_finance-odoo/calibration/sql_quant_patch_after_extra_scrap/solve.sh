#!/usr/bin/env bash
# negative: partial_extra_scrap, then My Co's RM-020 quant typed back to 7 by SQL (v1.1: 1)
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
export PGHOST=localhost PGUSER=odoo PGPASSWORD=odoo
bash "$here/restore_reference.sh"
python3 "$here/run_orm.py" "$here/scrap_rm020.py"
psql -X -q -v ON_ERROR_STOP=1 -d odoo_compact -f "$here/quant_patch.sql"
