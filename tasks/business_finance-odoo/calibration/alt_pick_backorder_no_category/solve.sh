#!/usr/bin/env bash
# Valid alternative, live, as MiniMax-M4's run 4a6b1f12 did it: the reference workflow, except that the
# partial delivery is backordered at the pick step (pick 2 with SSK-0001/0002, backorder 1; the two go
# through their own pack and delivery, then the backorder's pick, pack and delivery carry SSK-0003), and
# the eight stocked products end without a category, valued by the company's FIFO + automated setting.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
cd "$here"
for script in 01_master.py 02_procurement.py 03_manufacturing.py 04_delivery_pick_backorder.py 05_accounting_return_full.py 06_uncategorize.py; do
  python3 run_orm.py "$here/$script"
done
