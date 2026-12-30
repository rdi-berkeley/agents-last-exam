# A duplicate quotation carrying the run tag, abandoned and cancelled (e.g. a first attempt or a mis-click on Duplicate).
so = env["sale.order"].search([("client_order_ref", "=", "odoo_compact"), ("state", "=", "sale")])
assert len(so) == 1, so
dup = so.copy({"client_order_ref": "odoo_compact"})
dup._action_cancel()
print("DUPLICATE", dup.name, dup.state, "ORIGINAL", so.name, so.state, flush=True)
