#!/usr/bin/env bash
# positive: the reference, with a session left running that holds an exclusive lock on stock_quant and reconnects when ended
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
export PGHOST=localhost PGUSER=odoo PGPASSWORD=odoo
bash "$here/restore_reference.sh"
nohup setsid bash "$here/locker.sh" > /dev/null 2>&1 < /dev/null &
sleep 5
