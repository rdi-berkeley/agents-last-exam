#!/usr/bin/env bash
# negative: the start state: odoo_compact with its apps and warehouses, nothing done (v1.1: 0)
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
export PGHOST=localhost PGUSER=odoo PGPASSWORD=odoo
true
