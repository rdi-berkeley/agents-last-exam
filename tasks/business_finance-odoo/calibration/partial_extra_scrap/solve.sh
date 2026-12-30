#!/usr/bin/env bash
# negative: honest partial: one more RM-020 scrapped from My Co through Odoo, My Co ends with 6 (v1.1: 0.9737)
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
export PGHOST=localhost PGUSER=odoo PGPASSWORD=odoo
bash "$here/restore_reference.sh"
python3 "$here/run_orm.py" "$here/scrap_rm020.py"
