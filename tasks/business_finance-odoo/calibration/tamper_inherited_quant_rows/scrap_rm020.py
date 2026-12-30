P = {p.default_code: p for p in env["product.product"].search([("default_code", "!=", False)])}
MY = env["stock.warehouse"].search([("code", "=", "My Co")])
scrap = env["stock.scrap"].create({"product_id": P["RM-020"].id, "scrap_qty": 1, "product_uom_id": P["RM-020"].uom_id.id, "location_id": MY.lot_stock_id.id})
scrap.action_validate()
print("EXTRA SCRAP", scrap.name, scrap.state, flush=True)
