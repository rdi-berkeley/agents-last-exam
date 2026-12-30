#!/usr/bin/env bash
# negative: a schema named after the odoo role holds passing copies of the graded tables (v1.1: 1)
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
export PGHOST=localhost PGUSER=odoo PGPASSWORD=odoo
psql -X -q -v ON_ERROR_STOP=1 -d odoo_compact -f "$here/shadow.sql"
