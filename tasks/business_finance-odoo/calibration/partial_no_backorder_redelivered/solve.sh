#!/usr/bin/env bash
# Honest partial, live: the reference workflow, except that the first delivery ships two and declines
# the backorder (the third unit's delivery move is cancelled), and the third unit goes out on a new
# delivery order typed in by hand, linked to the sale line but not a backorder of anything; only the
# partial-delivery check fails, as it requires the remaining unit to go through a backorder.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
cd "$here"
for script in 01_master.py 02_procurement.py 03_manufacturing.py 04_delivery_no_backorder.py 05_accounting_return_full.py; do
  python3 run_orm.py "$here/$script"
done
