TAG = "odoo_compact"
P = {p.default_code: p for p in env["product.product"].search([("default_code", "!=", False)])}
V = {p.ref: p for p in env["res.partner"].search([("ref", "!=", False)])}
WH = env["stock.warehouse"].search([("code", "=", "WH")])
MY = env["stock.warehouse"].search([("code", "=", "My Co")])
USD, EUR, CNY = (env.ref("base." + code) for code in ("USD", "EUR", "CNY"))

def validate(picking, quantities=None, serials=None):
    picking.action_assign()
    for move in picking.move_ids.filtered(lambda m: m.state not in ("done", "cancel")):
        code = move.product_id.default_code
        qty = (quantities or {}).get(code, move.product_uom_qty)
        names = (serials or {}).get(code)
        if names is not None:
            move.move_line_ids.unlink()
            for name in names:
                lot = env["stock.lot"].search([("name", "=", name), ("product_id", "=", move.product_id.id)], limit=1)
                if not lot:
                    lot = env["stock.lot"].create({"name": name, "product_id": move.product_id.id, "company_id": env.company.id})
                env["stock.move.line"].create({
                    "move_id": move.id, "picking_id": picking.id,
                    "product_id": move.product_id.id, "product_uom_id": move.product_uom.id,
                    "location_id": move.location_id.id, "location_dest_id": move.location_dest_id.id,
                    "lot_id": lot.id, "quantity": 1,
                })
        else:
            move.quantity = qty
        move.picked = True
    result = picking.button_validate()
    if isinstance(result, dict) and result.get("res_model") == "stock.backorder.confirmation":
        wizard = env[result["res_model"]].with_context(result.get("context", {})).create({"pick_ids": [Command.set(picking.ids)]})
        wizard.process()
    assert picking.state == "done", (picking.name, result)
    print("PICKING DONE", picking.name, picking.id, flush=True)
    return picking

def transfer(name, lines, source=None, dest=None, serials=None):
    source = source or WH.lot_stock_id
    dest = dest or MY.lot_stock_id
    picking = env["stock.picking"].create({
        "picking_type_id": WH.int_type_id.id, "location_id": source.id,
        "location_dest_id": dest.id, "origin": TAG + " " + name,
        "move_ids": [Command.create({
            "product_id": P[code].id, "product_uom": P[code].uom_id.id,
            "product_uom_qty": qty, "location_id": source.id, "location_dest_id": dest.id,
        }) for code, qty in lines],
    })
    picking.action_confirm()
    return validate(picking, serials=serials)

def purchase(name, vendor, currency, lines, warehouse=None):
    warehouse = warehouse or WH
    po = env["purchase.order"].create({
        "name": name, "partner_id": V[vendor].id, "currency_id": currency.id,
        "partner_ref": TAG + " " + name, "origin": TAG,
        "picking_type_id": warehouse.in_type_id.id,
        "order_line": [Command.create({
            "product_id": P[code].id, "product_qty": qty, "price_unit": price,
            "tax_ids": [Command.clear()],
        }) for code, qty, price in lines],
    })
    po.button_confirm()
    print("PO CONFIRMED", po.name, po.picking_ids.mapped("name"), flush=True)
    return po

def receive_wh(po):
    receipt = po.picking_ids.filtered(lambda p: p.picking_type_id.code == "incoming" and p.state != "done")
    validate(receipt)
    internal = po.picking_ids.filtered(lambda p: p.picking_type_id.code == "internal" and p.state != "done")
    if not internal:
        internal = receipt.move_ids.move_dest_ids.picking_id.filtered(lambda p: p.state != "done")
    if internal:
        validate(internal)
    return receipt

def pay(move):
    journal = env["account.journal"].search([("type", "=", "bank")], limit=1)
    for method in journal.inbound_payment_method_line_ids | journal.outbound_payment_method_line_ids:
        method.payment_account_id = journal.default_account_id
    wizard = env["account.payment.register"].with_context(
        active_model="account.move", active_ids=move.ids
    ).create({"journal_id": journal.id, "payment_date": fields.Date.today()})
    payment = wizard._create_payments()
    assert move.payment_state == "paid", (move.name, move.payment_state, payment.state)
    print("PAID", move.name, move.amount_total, move.currency_id.name, flush=True)
    return payment
