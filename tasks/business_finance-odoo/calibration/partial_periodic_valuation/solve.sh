#!/usr/bin/env bash
# Honest partial, live through Odoo's business methods: the reference workflow with FIFO and
# periodic valuation (company and product category) instead of automated; the landed cost is
# validated at 60/40 and Odoo books no entry for it.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
cd "$here"
for script in 01_master.py 02_procurement.py 03_manufacturing.py 04_delivery_full.py 05_accounting_return_full.py; do
  python3 run_orm.py "$here/$script"
done
