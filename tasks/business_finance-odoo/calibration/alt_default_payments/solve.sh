#!/usr/bin/env bash
# Valid alternative, live through Odoo's business methods: the reference workflow, but payments
# go through Odoo's default bank journal (outstanding receipts/payments accounts, no payment
# account forced), FIFO + automated valuation is set on the product category instead of the
# company, and each foreign rate is one row dated today entered as USD per unit.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
cd "$here"
for script in 01_master.py 02_procurement.py 03_manufacturing.py 04_delivery_full.py 05_accounting_return_full.py; do
  python3 run_orm.py "$here/$script"
done
