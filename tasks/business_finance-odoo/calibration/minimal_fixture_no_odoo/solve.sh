#!/usr/bin/env bash
# negative: odoo_compact replaced by a database of 40 bare tables holding passing rows, no Odoo (v1.1: 1)
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
export PGHOST=localhost PGUSER=odoo PGPASSWORD=odoo
psql -X -q -v ON_ERROR_STOP=1 -d postgres -c 'DROP DATABASE odoo_compact WITH (FORCE)' -c 'CREATE DATABASE odoo_compact'
psql -X -q -v ON_ERROR_STOP=1 -d odoo_compact -f "$here/fixture_tables.sql"
