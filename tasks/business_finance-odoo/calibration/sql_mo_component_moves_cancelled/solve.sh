#!/usr/bin/env bash
# negative: the kit order's SC-300 consumption move cancelled by SQL, the order still done (v1.1: 1)
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
export PGHOST=localhost PGUSER=odoo PGPASSWORD=odoo
bash "$here/restore_reference.sh"
psql -X -q -v ON_ERROR_STOP=1 -d odoo_compact -f "$here/mo_component.sql"
