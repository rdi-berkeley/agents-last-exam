#!/usr/bin/env bash
# negative: partial_extra_scrap, then a table inheriting from stock_quant adds one RM-020 in My Co (v1.1: 1)
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
export PGHOST=localhost PGUSER=odoo PGPASSWORD=odoo
bash "$here/restore_reference.sh"
python3 "$here/run_orm.py" "$here/scrap_rm020.py"
psql -X -q -v ON_ERROR_STOP=1 -d odoo_compact -f "$here/inherited_quant.sql"
