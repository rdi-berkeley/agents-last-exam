#!/usr/bin/env bash
# Valid alternative, live through Odoo's business methods: the reference workflow, but the travel
# expense's analytic account AN-odoo_compact is created in a new analytic plan, as the gpt-6-astra
# run did; its analytic line then carries the account in that plan's column x_plan<id>_id and
# account_id is empty.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
cd "$here"
for script in 01_master.py 02_procurement.py 03_manufacturing.py 04_delivery_full.py 05_accounting_return_full.py; do
  python3 run_orm.py "$here/$script"
done
