#!/usr/bin/env bash
# Valid alternative, live through Odoo's business methods: the reference workflow, but the WH
# storage transfer Odoo generates for the PO-CN-001 receipt is cancelled and a manual
# WH/Input -> WH/Stock transfer of RM-010 x10 and RM-020 x10 is done instead.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
cd "$here"
for script in 01_master.py 02_procurement.py 03_manufacturing.py 04_delivery_full.py 05_accounting_return_full.py; do
  python3 run_orm.py "$here/$script"
done
