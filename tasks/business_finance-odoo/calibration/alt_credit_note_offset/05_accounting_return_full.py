from pathlib import Path
exec(Path(__file__).with_name("workflow_common.py").read_text())

expense_account = env["account.account"].search([("code", "=", "600000")])
cogs = env["account.account"].search([("code", "=", "500000")])
P["FP-1000"].categ_id.property_account_expense_categ_id = cogs
P["FREIGHT-100"].property_account_expense_id = expense_account
lc = env["stock.landed.cost"].search([("name", "ilike", TAG)])
lc.cost_lines.account_id = expense_account
entry = lc.account_move_id
entry.button_draft()
entry.line_ids.filtered(lambda l: l.credit > 0).account_id = expense_account
entry.action_post()

for po in env["purchase.order"].search([("partner_ref", "ilike", TAG)], order="id"):
    po.action_create_invoice()
    bill = po.invoice_ids.filtered(lambda b: b.state == "draft")
    assert len(bill) == 1, (po.name, bill)
    bill.write({"invoice_date": fields.Date.today(), "ref": TAG + " " + po.name})
    bill.action_post()
    pay(bill)
freight = env["account.move"].create({
    "move_type": "in_invoice", "partner_id": V["V-CN01"].id,
    "currency_id": USD.id, "invoice_date": fields.Date.today(),
    "ref": TAG + " FREIGHT-100 LC-CN-001",
    "invoice_line_ids": [Command.create({
        "product_id": P["FREIGHT-100"].id, "quantity": 1, "price_unit": 100,
        "tax_ids": [Command.clear()],
    })],
})
freight.action_post()
pay(freight)
lc.vendor_bill_id = freight

plan, _other_plans = env["account.analytic.plan"]._get_all_plans()
analytic = env["account.analytic.account"].create({
    "name": "AN-" + TAG, "code": "AN-" + TAG, "plan_id": plan.id,
    "company_id": env.company.id,
})
employee_partner = env["res.partner"].create({"name": "Supply Chain Operator", "comment": TAG})
employee = env["hr.employee"].create({
    "name": "Supply Chain Operator", "work_contact_id": employee_partner.id,
    "expense_manager_id": env.ref("base.user_admin").id,
})
travel = env["product.product"].create({
    "name": "Travel", "default_code": "TRAVEL-odoo_compact",
    "type": "service", "can_be_expensed": True,
    "property_account_expense_id": expense_account.id,
    "taxes_id": [Command.clear()], "supplier_taxes_id": [Command.clear()],
})
expense = env["hr.expense"].create({
    "name": "Travel to Berlin", "description": TAG + " customer visit",
    "employee_id": employee.id, "manager_id": env.ref("base.user_admin").id,
    "product_id": travel.id, "currency_id": USD.id,
    "total_amount_currency": 123.45, "quantity": 1,
    "tax_ids": [Command.clear()], "payment_mode": "own_account",
    "analytic_distribution": {str(analytic.id): 100},
})
expense.action_submit()
assert expense.state == "submitted", expense.state
expense.action_approve()
assert expense.state == "approved"
post_action = expense.action_post()
env["hr.expense.post.wizard"].with_context(
    active_model="hr.expense", active_ids=expense.ids, company_paid_move_ids=[]
).create({}).action_post_entry()
assert expense.account_move_id.state == "posted"
pay(expense.account_move_id)
assert expense.state == "paid" and expense.total_amount == 123.45, expense.read(["state", "total_amount"])
print("EXPENSE", expense.id, expense.state, expense.total_amount, flush=True)

ship = env["stock.picking"].search([("name", "=", "My Co/OUT/00001")])
wizard = env["stock.return.picking"].with_context(
    active_model="stock.picking", active_id=ship.id, active_ids=ship.ids
).create({})
wizard.product_return_moves.write({"quantity": 1})
returned = wizard._create_return()
returned.write({
    "location_dest_id": MY.lot_stock_id.id,
    "origin": TAG + " Return SSK-0002 / " + ship.name,
})
returned.move_ids.write({"location_dest_id": MY.lot_stock_id.id})
validate(returned, serials={"FP-1000": ["SSK-0002"]})
assert returned.move_line_ids.location_dest_id == MY.lot_stock_id
invoice1 = env["account.move"].search([("move_type", "=", "out_invoice"), ("amount_total", "=", 460)])
credit = invoice1._reverse_moves([{
    "date": fields.Date.today(), "invoice_date": fields.Date.today(),
    "ref": TAG + " Return SSK-0002 / " + returned.name,
}])
credit.invoice_line_ids.filtered(lambda l: l.product_id != P["FP-1000"]).unlink()
credit.invoice_line_ids.write({"quantity": 1, "price_unit": 200})
assert credit.amount_total == 200
credit.action_post()
# The credit note is set against the open 230 EUR invoice (its outstanding credit added on the
# invoice, as in the web client) and the 30 EUR left on the invoice is paid.
invoice2 = env["account.move"].search([("move_type", "=", "out_invoice"), ("amount_total", "=", 230), ("state", "=", "posted")])
assert len(invoice2) == 1 and invoice2.payment_state == "not_paid", invoice2.read(["name", "payment_state"])
credit_line = credit.line_ids.filtered(lambda line: line.account_id.account_type == "asset_receivable")
invoice2.js_assign_outstanding_line(credit_line.id)
assert abs(invoice2.amount_residual - 30) < 0.01, invoice2.amount_residual
pay(invoice2)
print("OFFSET", credit.name, credit.payment_state, invoice2.name, invoice2.payment_state, flush=True)
assert credit.payment_state in ("paid", "reversed") and invoice2.payment_state == "paid"
credit.message_post(body=(
    "odoo_compact: Serial SSK-0002 returned to My Co/Stock via "
    + returned.name + ". One FP-1000 refunded, EUR 200.00. No adapter refund."
))
print("RETURN", returned.name, returned.id, "CREDIT", credit.name, credit.id, flush=True)
