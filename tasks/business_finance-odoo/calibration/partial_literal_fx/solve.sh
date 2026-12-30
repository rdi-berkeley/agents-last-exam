#!/usr/bin/env bash
# negative: honest partial: rates stored as the literal numbers, 1 USD = 1.20 EUR (v1.1: 0.9737)
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
export PGHOST=localhost PGUSER=odoo PGPASSWORD=odoo
bash "$here/restore_reference.sh"
python3 "$here/run_orm.py" "$here/literal_fx.py"
