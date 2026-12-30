from pathlib import Path
exec(Path(__file__).with_name("workflow_common.py").read_text())
# SA-200 has MTO + Manufacture: the board MO was generated from the kit MO; it carries no run tag.
sa = env["mrp.production"].search([("product_id", "=", P["SA-200"].id), ("state", "not in", ["done", "cancel"])])
assert len(sa) == 1 and sa.product_qty == 3, sa.read(["name", "origin", "product_qty", "state"])
print("AUTO SA MO", sa.name, "origin:", sa.origin, flush=True)
sa.action_confirm()
sa.action_assign()
sa.workorder_ids.button_start()
# Release reservations so the damaged unit can be removed before replenishment.
sa.move_raw_ids.picked = False
sa.move_raw_ids._do_unreserve()
scrap = env["stock.scrap"].create({
    "product_id": P["RM-030"].id, "scrap_qty": 1,
    "product_uom_id": P["RM-030"].uom_id.id, "location_id": MY.lot_stock_id.id,
    "production_id": sa.id, "origin": TAG + " damaged microcontroller during SMT",
})
result = scrap.action_validate()
assert scrap.state == "done", result
sa.action_assign()
micro = sa.move_raw_ids.filtered(lambda m: m.product_id == P["RM-030"])
print("SHORTAGE", micro.product_uom_qty, micro.quantity, flush=True)
assert micro.quantity == 2 and micro.product_uom_qty == 3
sa.message_post(body="odoo_compact: One RM-030 scrapped during SMT. Only 2 of 3 required units available. Replacement ordered on PO-US-003.")
# Persist the shortage before creating the recovery procurement.
env.cr.commit()
replacement = purchase("PO-US-003", "V-US01", USD, [("RM-030", 1, 20)])
receive_wh(replacement)
transfer("Shortage recovery PO-US-003", [("RM-030", 1)])
sa.action_assign()
sa.write({"qty_producing": 3})
sa._set_qty_producing()
sa.move_raw_ids.picked = True
sa.workorder_ids.button_finish()
sa.workorder_ids.write({"duration": 90})
result = sa.button_mark_done()
assert sa.state == "done", result
print("BOARD MO DONE", sa.name, sa.workorder_ids.duration, flush=True)

fp = env["mrp.production"].search([("product_id", "=", P["FP-1000"].id), ("state", "!=", "done")])
assert len(fp) == 1 and fp.product_qty == 3, fp
print("FP MO origin (untouched)", fp.origin, flush=True)
fp.action_assign()
lots = env["stock.lot"].create([
    {"name": name, "product_id": P["FP-1000"].id, "company_id": env.company.id}
    for name in ["SSK-0001", "SSK-0002", "SSK-0003"]
])
fp.write({"lot_producing_ids": [Command.set(lots.ids)], "qty_producing": 3})
fp._set_qty_producing()
for move in fp.move_raw_ids:
    if move.product_id.tracking == "serial":
        assert len(move.move_line_ids.lot_id) == 3
    move.picked = True
fp.workorder_ids.button_start()
fp.workorder_ids.button_finish()
fp.workorder_ids.write({"duration": 45})
result = fp.button_mark_done()
assert fp.state == "done", result
print("KIT MO DONE", fp.name, fp.lot_producing_ids.mapped("name"), flush=True)
