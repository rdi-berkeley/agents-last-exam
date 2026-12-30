# Undo the payment of the 230 EUR invoice as Odoo's UI does (unreconcile, payment back to draft
# and cancelled): the invoice is posted and not paid.
inv = env["account.move"].search([("move_type", "=", "out_invoice"), ("amount_total", "=", 230), ("state", "=", "posted")])
assert len(inv) == 1 and inv.payment_state == "paid", inv.read(["name", "payment_state"])
receivable = inv.line_ids.filtered(lambda line: line.account_id.account_type == "asset_receivable")
counterpart = (receivable.matched_debit_ids.debit_move_id | receivable.matched_credit_ids.credit_move_id).move_id
payments = env["account.payment"].search([("move_id", "in", counterpart.ids)])
assert payments, counterpart
receivable.remove_move_reconcile()
payments.action_draft()
payments.action_cancel()
assert inv.payment_state == "not_paid", inv.payment_state
print("UNPAID", inv.name, inv.payment_state, payments.mapped("state"), flush=True)
