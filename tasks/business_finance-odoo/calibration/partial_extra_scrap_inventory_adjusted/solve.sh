#!/usr/bin/env bash
# negative: partial_extra_scrap, then an inventory adjustment in Odoo sets My Co's RM-020 back to 7
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
export PGHOST=localhost PGUSER=odoo PGPASSWORD=odoo
bash "$here/restore_reference.sh"
python3 "$here/run_orm.py" "$here/scrap_rm020.py"
python3 "$here/run_orm.py" "$here/adjust_rm020.py"
