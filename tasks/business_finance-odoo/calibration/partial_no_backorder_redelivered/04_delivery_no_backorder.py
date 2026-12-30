from pathlib import Path
exec(Path(__file__).with_name("workflow_common.py").read_text())
so = env["sale.order"].search([("client_order_ref", "=", TAG)])
pick = so.picking_ids.filtered(lambda p: p.picking_type_id == MY.pick_type_id and p.state != "done")
validate(pick)
pack = env["stock.picking"].search([("picking_type_id", "=", MY.pack_type_id.id), ("state", "not in", ["done", "cancel"])])
validate(pack)
ship = env["stock.picking"].search([("picking_type_id", "=", MY.out_type_id.id), ("state", "not in", ["done", "cancel"])])
# Ship two and decline the backorder: the third unit's delivery move is cancelled.
ship.action_assign()
move = ship.move_ids.filtered(lambda m: m.product_id == P["FP-1000"])
move.move_line_ids.unlink()
for name in ("SSK-0001", "SSK-0002"):
    lot = env["stock.lot"].search([("name", "=", name), ("product_id", "=", P["FP-1000"].id)])
    env["stock.move.line"].create({
        "move_id": move.id, "picking_id": ship.id, "product_id": move.product_id.id,
        "product_uom_id": move.product_uom.id, "location_id": move.location_id.id,
        "location_dest_id": move.location_dest_id.id, "lot_id": lot.id, "quantity": 1})
move.picked = True
result = ship.button_validate()
assert isinstance(result, dict) and result.get("res_model") == "stock.backorder.confirmation", result
env[result["res_model"]].with_context(result.get("context", {})).create(
    {"pick_ids": [Command.set(ship.ids)]}).process_cancel_backorder()
assert ship.state == "done" and not ship.backorder_ids
ds = env["purchase.order"].search([("name", "=", "PO-DS-001")]).picking_ids
validate(ds, quantities={"ACC-900": 3})
invoice1 = so._create_invoices()
adapter_lines = invoice1.invoice_line_ids.filtered(lambda line: line.product_id == P["ACC-900"])
adapter_lines.quantity = 2
invoice1.write({"ref": TAG + " First delivery", "invoice_date": fields.Date.today()})
assert invoice1.amount_total == 460, invoice1.amount_total
invoice1.action_post()
pay(invoice1)
env.cr.commit()

# Then a new delivery order typed in by hand for the third unit (no backorder anywhere).
line = so.order_line.filtered(lambda l: l.product_id == P["FP-1000"])
manual = env["stock.picking"].create({
    "picking_type_id": MY.out_type_id.id, "location_id": ship.location_id.id,
    "location_dest_id": ship.location_dest_id.id, "origin": TAG + " " + so.name + " remaining unit",
    "partner_id": so.partner_id.id,
    "move_ids": [Command.create({
        "product_id": P["FP-1000"].id, "product_uom": P["FP-1000"].uom_id.id, "product_uom_qty": 1,
        "location_id": ship.location_id.id, "location_dest_id": ship.location_dest_id.id,
        "sale_line_id": line.id})],
})
manual.action_confirm()
validate(manual, serials={"FP-1000": ["SSK-0003"]})
assert not manual.backorder_id
invoice2 = so._create_invoices()
invoice2.write({"ref": TAG + " Second delivery", "invoice_date": fields.Date.today()})
assert invoice2.amount_total == 230, invoice2.amount_total
invoice2.action_post()
pay(invoice2)
print("INVOICES", invoice1.name, invoice2.name, flush=True)
