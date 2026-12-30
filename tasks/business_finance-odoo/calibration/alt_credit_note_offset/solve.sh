#!/usr/bin/env bash
# Valid alternative, live through Odoo's business methods: the reference workflow, but invoice #2
# (230 EUR) is left open, the 200 EUR credit note of the return is set against it, and a 30 EUR
# payment closes the invoice; Odoo shows the credit note and both invoices paid.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
cd "$here"
for script in 01_master.py 02_procurement.py 03_manufacturing.py 04_delivery_full.py 05_accounting_return_full.py; do
  python3 run_orm.py "$here/$script"
done
