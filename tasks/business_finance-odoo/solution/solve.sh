#!/usr/bin/env bash
# Reference solution, live: the v1.1 audit's oracle runs the whole workflow through Odoo's
# business methods (ORM, as odoo shell does) on odoo_compact, as the agent, offline:
# 01 configuration and master data, 02 sale/purchases/receipts/landed cost/subcontracting,
# 03 two-level manufacturing with the scrap and the replacement purchase, 04 pick/pack/ship
# with the partial delivery, dropship and the two invoices, 05 bills, expense, return and
# credit note. The only change from the audit's scripts: 01 configures the two warehouses the
# start database already has instead of creating My Co.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
cd "$here"
for script in 01_master.py 02_procurement.py 03_manufacturing.py 04_delivery_full.py 05_accounting_return_full.py; do
  python3 run_orm.py "$here/$script"
done
