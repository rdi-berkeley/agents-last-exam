#!/usr/bin/env bash
# positive: the reference plus a cancelled duplicate quotation carrying the run tag (v1.1: 0.8158)
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
export PGHOST=localhost PGUSER=odoo PGPASSWORD=odoo
bash "$here/restore_reference.sh"
python3 "$here/run_orm.py" "$here/cancelled_dup.py"
