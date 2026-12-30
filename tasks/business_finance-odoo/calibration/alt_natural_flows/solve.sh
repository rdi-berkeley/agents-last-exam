#!/usr/bin/env bash
# Valid alternative, live, through Odoo's business methods (the v1.1 audit's case): SA-200 is
# MTO + Manufacture, so its order is generated from the kit order (origin = the kit order, no
# run tag); the generated resupply transfer is validated as Odoo made it; the dropship is
# received 2 then 1 (backorder), so both invoices come from delivered quantities unedited; the
# kit order's origin is left as Odoo set it; one consolidated bill for ChipWorld's two orders.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
cd "$here"
for script in 01_master_alt.py 02_procurement_alt.py 03_manufacturing_alt.py 04_delivery_alt.py 05_accounting_alt.py; do
  python3 run_orm.py "$here/$script"
done
