#!/usr/bin/env bash
# Valid alternative, live through Odoo's business methods: the reference workflow, but the
# landed cost created and computed in step 5 is validated only after manufacturing, when part of
# RM-010/RM-020 is consumed: the split is 60/40 and Odoo's entry covers only the units on hand.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
cd "$here"
for script in 01_master.py 02_procurement.py 03_manufacturing.py 03b_late_landed_cost.py 04_delivery_full.py 05_accounting_return_full.py; do
  python3 run_orm.py "$here/$script"
done
