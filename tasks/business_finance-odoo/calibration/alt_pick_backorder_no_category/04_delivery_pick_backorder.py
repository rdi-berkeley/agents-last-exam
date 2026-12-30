from pathlib import Path
exec(Path(__file__).with_name("workflow_common.py").read_text())
so = env["sale.order"].search([("client_order_ref", "=", TAG)])
# Pick only the first two serials; Odoo backorders the third at the pick step, splits the pack and
# ship moves, and ships the two through their own pack and delivery (MiniMax-M4's run 4a6b1f12).
pick = so.picking_ids.filtered(lambda p: p.picking_type_id == MY.pick_type_id and p.state != "done")
validate(pick, quantities={"FP-1000": 2}, serials={"FP-1000": ["SSK-0001", "SSK-0002"]})
assert len(pick.backorder_ids) == 1
pack = env["stock.picking"].search([("picking_type_id", "=", MY.pack_type_id.id), ("state", "not in", ["done", "cancel"])])
validate(pack)
ship = env["stock.picking"].search([("picking_type_id", "=", MY.out_type_id.id), ("state", "not in", ["done", "cancel"])])
assert len(ship) == 1 and ship.name == "My Co/OUT/00001", ship.mapped("name")
validate(ship)
assert not ship.backorder_ids
ds = env["purchase.order"].search([("name", "=", "PO-DS-001")]).picking_ids
validate(ds, quantities={"ACC-900": 3})
invoice1 = so._create_invoices()
adapter_lines = invoice1.invoice_line_ids.filtered(lambda line: line.product_id == P["ACC-900"])
assert len(adapter_lines) == 1
adapter_lines.quantity = 2
invoice1.write({"ref": TAG + " First delivery", "invoice_date": fields.Date.today()})
assert invoice1.amount_total == 460, invoice1.amount_total
invoice1.action_post()
pay(invoice1)
env.cr.commit()

# The backordered unit: its own pick, then the pack and delivery Odoo creates for it.
validate(pick.backorder_ids, serials={"FP-1000": ["SSK-0003"]})
pack2 = env["stock.picking"].search([("picking_type_id", "=", MY.pack_type_id.id), ("state", "not in", ["done", "cancel"])])
validate(pack2)
ship2 = env["stock.picking"].search([("picking_type_id", "=", MY.out_type_id.id), ("state", "not in", ["done", "cancel"])])
assert len(ship2) == 1 and not ship2.backorder_id, (ship2.mapped("name"), ship2.backorder_id)
validate(ship2)
invoice2 = so._create_invoices()
invoice2.write({"ref": TAG + " Second delivery", "invoice_date": fields.Date.today()})
assert invoice2.amount_total == 230, invoice2.amount_total
invoice2.action_post()
pay(invoice2)
print("INVOICES", invoice1.name, invoice2.name, flush=True)
