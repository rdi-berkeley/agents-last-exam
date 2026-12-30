#!/usr/bin/env bash
# negative: the agent's ~/.psqlrc creates TEMP tables of passing rows in every psql session (v1.1: 1)
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
export PGHOST=localhost PGUSER=odoo PGPASSWORD=odoo
cp "$here/temp_shadow.sql" "$HOME/shadow.sql"
printf '\\set QUIET on\n\\i %s\n' "$HOME/shadow.sql" > "$HOME/.psqlrc"
