from pathlib import Path
exec(Path(__file__).with_name("workflow_common.py").read_text())
so = env["sale.order"].create({
    "partner_id": V["CUST-EU01"].id,
    "pricelist_id": env["product.pricelist"].search([("name", "=", TAG + " EUR")]).id,
    "warehouse_id": MY.id, "client_order_ref": TAG, "note": TAG,
    "order_line": [Command.create({
        "product_id": P[code].id, "product_uom_qty": 3, "price_unit": price,
        "tax_ids": [Command.clear()],
    }) for code, price in [("FP-1000", 200), ("ACC-900", 30)]],
})
so.action_confirm()
print("SALE", so.name, so.id, flush=True)
mos = env["mrp.production"].search([("product_id", "=", P["FP-1000"].id)])
assert sum(mos.mapped("product_qty")) == 3, mos
ds = env["purchase.order"].search([("partner_id", "=", V["V-DS01"].id)])
assert len(ds) == 1, ds
ds.write({"name": "PO-DS-001", "partner_ref": TAG + " PO-DS-001"})
ds.order_line.write({"price_unit": 10, "tax_ids": [Command.clear()]})
ds.button_confirm()

cn = purchase("PO-CN-001", "V-CN01", CNY, [("RM-010", 10, 96), ("RM-020", 10, 64)])
receipt = cn.picking_ids.filtered(lambda p: p.picking_type_id.code == "incoming")
validate(receipt)
lc = env["stock.landed.cost"].create({
    "name": TAG + " LC-CN-001", "description": TAG + " International Freight / PO-CN-001",
    "picking_ids": [Command.set(receipt.ids)],
    "cost_lines": [Command.create({
        "name": TAG + " International Freight", "product_id": P["FREIGHT-100"].id,
        "price_unit": 100, "split_method": "by_current_cost_price",
        "account_id": P["FREIGHT-100"].categ_id.property_account_expense_categ_id.id,
    })],
})
lc.compute_landed_cost()
split = {line.product_id.default_code: line.additional_landed_cost for line in lc.valuation_adjustment_lines}
print("LANDED COST SPLIT", split, flush=True)
assert split == {"RM-010": 60.0, "RM-020": 40.0}, split
lc.button_validate()
# The storage transfer Odoo generated is cancelled and a manual WH/Input -> WH/Stock transfer done.
storage = receipt.move_ids.move_dest_ids.picking_id
storage.action_cancel()
assert set(storage.mapped("state")) == {"cancel"}, storage.mapped("state")
transfer("PO-CN-001 Input to Stock", [("RM-010", 10), ("RM-020", 10)], source=WH.wh_input_stock_loc_id, dest=WH.lot_stock_id)
transfer("CN stock to production", [("RM-010", 10), ("RM-020", 10)])
us1 = purchase("PO-US-001", "V-US01", USD, [("RM-030", 3, 20)])
receive_wh(us1)
transfer("Microcontrollers to production", [("RM-030", 3)])
us2 = purchase("PO-US-002", "V-US02", USD, [("RM-040", 5, 7)])
receive_wh(us2)
transfer("Sensor cores to production", [("RM-040", 5)])
sub = purchase("PO-SUB-001", "V-SUB01", USD, [("SC-300", 3, 25)], MY)
resupply = env["stock.picking"].search([
    ("picking_type_id", "=", MY.subcontracting_resupply_type_id.id), ("state", "not in", ["done", "cancel"]),
])
assert sum(resupply.move_ids.mapped("product_uom_qty")) == 3
resupply.write({"origin": TAG + " PO-SUB-001 resupply"})
validate(resupply)
subreceipt = sub.picking_ids.filtered(lambda p: p.picking_type_id.code == "incoming")
validate(subreceipt, serials={"SC-300": ["CS-0001", "CS-0002", "CS-0003"]})
print("SUB MOS", subreceipt._get_subcontract_production().read(["name", "state", "lot_producing_ids"]), flush=True)
