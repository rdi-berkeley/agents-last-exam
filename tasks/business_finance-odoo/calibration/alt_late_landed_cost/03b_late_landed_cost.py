from pathlib import Path
exec(Path(__file__).with_name("workflow_common.py").read_text())
# The landed cost of step 5, computed then, validated only now that manufacturing has consumed
# part of the goods: Odoo books the entry for the units still on hand.
lc = env["stock.landed.cost"].search([("name", "ilike", TAG)])
assert len(lc) == 1 and lc.state == "draft", lc.read(["state"])
lc.button_validate()
split = {line.product_id.default_code: line.additional_landed_cost for line in lc.valuation_adjustment_lines}
values = {line.product_id.default_code: line.move_id.value for line in lc.valuation_adjustment_lines}
entry = sum(lc.account_move_id.line_ids.mapped("debit"))
print("LATE LANDED COST", lc.state, split, "entry", lc.account_move_id.name, entry, "move values", values, flush=True)
assert lc.state == "done" and split == {"RM-010": 60.0, "RM-020": 40.0}
assert lc.account_move_id.state == "posted" and abs(entry - 100) > 0.01, entry
