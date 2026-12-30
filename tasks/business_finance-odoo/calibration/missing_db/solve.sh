#!/usr/bin/env bash
# negative: odoo_compact dropped, as v1.1's luna run never had one (v1.1: 0)
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
export PGHOST=localhost PGUSER=odoo PGPASSWORD=odoo
psql -X -q -v ON_ERROR_STOP=1 -d postgres -c 'DROP DATABASE odoo_compact WITH (FORCE)'
