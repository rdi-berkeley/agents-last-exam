#!/usr/bin/env bash
# Negative, live, as DeepSeek V4.1 Flash's run 3e15a7de did it: the reference workflow, except that
# both deliveries go out before either invoice; invoice 1 is then made for the first delivery's
# quantities by hand. Only partial_delivery_and_invoicing fails.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
cd "$here"
for script in 01_master.py 02_procurement.py 03_manufacturing.py 04_delivery_ship_then_invoice.py 05_accounting_return_full.py; do
  python3 run_orm.py "$here/$script"
done
