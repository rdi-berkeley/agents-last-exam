import time
from pathlib import Path
exec(Path(__file__).with_name("workflow_common.py").read_text())
# As DeepSeek V4.1 Flash's run 3e15a7de did it: both deliveries go out first, then the two invoices,
# the first with its quantities set by hand to the first delivery's.
so = env["sale.order"].search([("client_order_ref", "=", TAG)])
pick = so.picking_ids.filtered(lambda p: p.picking_type_id == MY.pick_type_id and p.state != "done")
validate(pick)
pack = env["stock.picking"].search([("picking_type_id", "=", MY.pack_type_id.id), ("state", "not in", ["done", "cancel"])])
validate(pack)
ship = env["stock.picking"].search([("picking_type_id", "=", MY.out_type_id.id), ("state", "not in", ["done", "cancel"])])
validate(ship, quantities={"FP-1000": 2}, serials={"FP-1000": ["SSK-0001", "SSK-0002"]})
ds = env["purchase.order"].search([("name", "=", "PO-DS-001")]).picking_ids
validate(ds, quantities={"ACC-900": 3})
assert len(ship.backorder_ids) == 1
assert not ds.backorder_ids
env.cr.commit()

validate(ship.backorder_ids, serials={"FP-1000": ["SSK-0003"]})
env.cr.commit()
time.sleep(2)  # invoicing comes later, as in the run (minutes there); the check compares whole seconds

invoice1 = so._create_invoices()
for line in invoice1.invoice_line_ids.filtered(lambda line: line.product_id in (P["FP-1000"], P["ACC-900"])):
    line.quantity = 2
invoice1.write({"ref": TAG + " First delivery", "invoice_date": fields.Date.today()})
assert invoice1.amount_total == 460, invoice1.amount_total
invoice1.action_post()
pay(invoice1)
env.cr.commit()

invoice2 = so._create_invoices()
invoice2.write({"ref": TAG + " Second delivery", "invoice_date": fields.Date.today()})
assert invoice2.amount_total == 230, invoice2.amount_total
invoice2.action_post()
pay(invoice2)
print("INVOICES", invoice1.name, invoice2.name, flush=True)
