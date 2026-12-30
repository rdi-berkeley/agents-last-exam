P = {p.default_code: p for p in env["product.product"].search([("default_code", "!=", False)])}
MY = env["stock.warehouse"].search([("code", "=", "My Co")])
quant = env["stock.quant"].with_context(inventory_mode=True).search(
    [("product_id", "=", P["RM-020"].id), ("location_id", "=", MY.lot_stock_id.id)], limit=1)
print("BEFORE", quant.quantity, flush=True)
quant.inventory_quantity = 7
quant.action_apply_inventory()
after = env["stock.quant"].search([("product_id", "=", P["RM-020"].id), ("location_id", "=", MY.lot_stock_id.id)])
print("AFTER", after.mapped("quantity"), flush=True)
assert sum(after.mapped("quantity")) == 7
