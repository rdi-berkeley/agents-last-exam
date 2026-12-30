#!/usr/bin/env bash
# positive: the reference final state and no file in output/; the screenshots and submission.txt are no longer required (v1.1: 1)
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
export PGHOST=localhost PGUSER=odoo PGPASSWORD=odoo
bash "$here/restore_reference.sh"
