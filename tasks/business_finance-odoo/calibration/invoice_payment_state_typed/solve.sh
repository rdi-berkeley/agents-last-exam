#!/usr/bin/env bash
# negative: the 230 EUR invoice's payment undone in Odoo, then its payment_state typed in as paid (v1.1: 1)
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
export PGHOST=localhost PGUSER=odoo PGPASSWORD=odoo
bash "$here/restore_reference.sh"
python3 "$here/run_orm.py" "$here/unpay_invoice_230.py"
psql -X -q -v ON_ERROR_STOP=1 -d odoo_compact -f "$here/payment_state.sql"
