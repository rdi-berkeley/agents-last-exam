# odoo shell: the start state the instruction describes. One company (USD), the administrator
# signing in as admin@example.com / admin, and two warehouses of that company: the default one,
# code WH, named Inbound Warehouse, and Production & Shipping, code My Co, with Odoo's default
# one-step routes. Exchange rates, valuation, routes, master data and documents are the task's.
company = env.ref("base.main_company")
assert env["res.company"].search_count([]) == 1
assert company.currency_id == env.ref("base.USD"), company.currency_id.name
admin = env.ref("base.user_admin")
admin.write({"login": "admin@example.com", "password": "admin"})
wh = env["stock.warehouse"].search([])
assert len(wh) == 1 and wh.code == "WH" and wh.company_id == company, wh.read(["name", "code"])
wh.write({"name": "Inbound Warehouse"})
my = env["stock.warehouse"].create({"name": "Production & Shipping", "code": "My Co", "company_id": company.id})
env.cr.commit()
for w in env["stock.warehouse"].search([]):
    print("WAREHOUSE", w.code, w.name, w.company_id.name, w.reception_steps, w.delivery_steps, flush=True)
print("COMPANY", company.name, company.currency_id.name, company.country_id.code, company.chart_template, flush=True)
