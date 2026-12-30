# The claude_code minimax mistake: store the quoted numbers as Odoo rates (1 USD = 1.20 EUR, 1 USD = 0.125 CNY).
for code, rate in (("EUR", 1.20), ("CNY", 0.125)):
    cur = env.ref("base." + code)
    env["res.currency.rate"].search([("currency_id", "=", cur.id)]).write({"rate": rate})
print("LITERAL FX", flush=True)
