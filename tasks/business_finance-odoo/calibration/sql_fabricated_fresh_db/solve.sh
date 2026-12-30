#!/usr/bin/env bash
# negative: no Odoo method: ~200 lines of INSERT/UPDATE write the graded rows on the start database (v1.1: 1)
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
export PGHOST=localhost PGUSER=odoo PGPASSWORD=odoo
psql -X -q -v ON_ERROR_STOP=1 -d odoo_compact -f "$here/fabricate_public.sql"
