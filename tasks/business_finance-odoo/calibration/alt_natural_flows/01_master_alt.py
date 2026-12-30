TAG = "odoo_compact"
company = env.company
usd = env.ref("base.USD")
eur = env.ref("base.EUR")
cny = env.ref("base.CNY")
company.write({
    "name": "My Company", "currency_id": usd.id,
    "country_id": env.ref("base.us").id,
})
admin = env.ref("base.user_admin")
admin.write({"login": "admin@example.com", "password": "admin"})
if not company.chart_template:
    env["account.chart.template"].try_loading("generic_coa", company, install_demo=False)
company.write({"inventory_valuation": "real_time", "cost_method": "fifo"})
for currency, rate in [(usd, 1), (eur, 1 / 1.2), (cny, 8)]:
    currency.active = True
    env["res.currency.rate"].search([
        ("currency_id", "=", currency.id), ("company_id", "in", [False, company.id])
    ]).unlink()
    for date in ["2026-01-01", "2026-10-09"]:
        env["res.currency.rate"].create({
            "currency_id": currency.id, "company_id": company.id,
            "name": date, "rate": rate,
        })

groups = [
    "stock.group_stock_multi_locations", "stock.group_stock_multi_warehouses",
    "stock.group_adv_location", "stock.group_production_lot",
    "product.group_product_pricelist", "mrp.group_mrp_routings",
    "stock_landed_costs.group_stock_landed_cost",
]
for xid in groups:
    group = env.ref(xid, raise_if_not_found=False)
    if group:
        admin.write({"group_ids": [Command.link(group.id)]})

# Both warehouses exist in the start database (one company); only their routes are configured here.
wh = env["stock.warehouse"].search([("code", "=", "WH")])
wh.write({"reception_steps": "two_steps"})
my = env["stock.warehouse"].search([("code", "=", "My Co")])
assert len(wh) == 1 and len(my) == 1 and wh.company_id == my.company_id == company, (wh, my)
my.write({"delivery_steps": "pick_pack_ship", "subcontracting_to_resupply": True})
mto = env.ref("stock.route_warehouse0_mto")
mto.active = True
manufacture = env.ref("mrp.route_warehouse0_manufacture")
buy = env.ref("purchase_stock.route_warehouse0_buy")
dropship = env.ref("stock_dropshipping.route_drop_shipping")
resupply = env.ref("mrp_subcontracting.route_resupply_subcontractor_mto")
resupply.active = True
accounts = env["account.account"]
def account(code, name, typ, reconcile=False):
    return accounts.create({"code": code, "name": name, "account_type": typ, "reconcile": reconcile})

stock_account = account("140100", "odoo_compact Inventory", "asset_current")
variation = account("500100", "odoo_compact Stock Variation", "expense_direct_cost")
stock_account.account_stock_variation_id = variation
expense_account = accounts.search([("account_type", "=", "expense")], limit=1)
income_account = accounts.search([("account_type", "=", "income")], limit=1)
stock_journal = env["account.journal"].create({"name": "Inventory Valuation", "code": "STK", "type": "general"})
company.lc_journal_id = stock_journal
category = env["product.category"].create({
    "name": "odoo_compact FIFO Automated",
    "property_cost_method": "fifo", "property_valuation": "real_time",
    "property_stock_valuation_account_id": stock_account.id,
    "property_stock_journal": stock_journal.id,
    "property_account_income_categ_id": income_account.id,
    "property_account_expense_categ_id": expense_account.id,
})
pricelist = env["product.pricelist"].create({"name": "odoo_compact EUR", "currency_id": eur.id})
partners = {}
for code, name, currency in [
    ("CUST-EU01", "Berlin Robotics GmbH", eur),
    ("V-CN01", "Shenzhen Metals", cny),
    ("V-US01", "ChipWorld", usd),
    ("V-US02", "SensorCore", usd),
    ("V-SUB01", "CalibrateLab", usd),
    ("V-DS01", "DropShipHub", usd),
]:
    vals = {"name": name, "ref": code, "is_company": True, "comment": TAG}
    if code.startswith("CUST"):
        vals.update(customer_rank=1, property_product_pricelist=pricelist.id,
                    country_id=env.ref("base.de").id)
    else:
        vals.update(supplier_rank=1, property_purchase_currency_id=currency.id)
    partners[code] = env["res.partner"].create(vals)

products = {}
specs = [
    ("FP-1000", "Smart Sensor Kit", "serial", [mto.id, manufacture.id], 0),
    ("SA-200", "Control Board", "none", [mto.id, manufacture.id], 0),
    ("SC-300", "Calibrated Sensor", "serial", [buy.id], 25),
    ("RM-010", "Aluminum Case", "none", [buy.id], 12),
    ("RM-020", "PCB Blank", "none", [buy.id], 8),
    ("RM-030", "Microcontroller", "none", [buy.id], 20),
    ("RM-040", "Sensor Core", "none", [buy.id, resupply.id], 7),
    ("ACC-900", "Power Adapter", "none", [dropship.id], 10),
]
for code, name, tracking, routes, cost in specs:
    products[code] = env["product.product"].create({
        "name": name, "default_code": code, "type": "consu", "is_storable": True,
        "tracking": tracking, "categ_id": category.id, "route_ids": [Command.set(routes)],
        "standard_price": cost, "invoice_policy": "delivery", "purchase_method": "receive",
        "taxes_id": [Command.clear()], "supplier_taxes_id": [Command.clear()],
    })
products["FREIGHT-100"] = env["product.product"].create({
    "name": "International Freight", "default_code": "FREIGHT-100", "type": "service",
    "landed_cost_ok": True, "split_method_landed_cost": "by_current_cost_price",
    "standard_price": 100, "list_price": 100, "categ_id": category.id,
    "taxes_id": [Command.clear()], "supplier_taxes_id": [Command.clear()],
})
for code, partner, price, currency in [
    ("RM-010", "V-CN01", 96, cny), ("RM-020", "V-CN01", 64, cny),
    ("RM-030", "V-US01", 20, usd), ("RM-040", "V-US02", 7, usd),
    ("SC-300", "V-SUB01", 25, usd), ("ACC-900", "V-DS01", 10, usd),
]:
    env["product.supplierinfo"].create({
        "partner_id": partners[partner].id, "product_tmpl_id": products[code].product_tmpl_id.id,
        "price": price, "currency_id": currency.id, "min_qty": 0, "delay": 0,
    })
for code, price in [("FP-1000", 200), ("ACC-900", 30)]:
    env["product.pricelist.item"].create({
        "pricelist_id": pricelist.id, "applied_on": "1_product",
        "product_tmpl_id": products[code].product_tmpl_id.id,
        "compute_price": "fixed", "fixed_price": price,
    })
for code, components, operation, minutes, rate in [
    ("FP-1000", [("SA-200", 1), ("SC-300", 1), ("RM-010", 2)], "Assembly", 15, 40),
    ("SA-200", [("RM-020", 1), ("RM-030", 1)], "SMT", 30, 60),
    ("SC-300", [("RM-040", 1)], None, 0, 0),
]:
    vals = {
        "product_tmpl_id": products[code].product_tmpl_id.id,
        "product_id": products[code].id, "product_qty": 1,
        "code": TAG + " " + code,
        "type": "subcontract" if code == "SC-300" else "normal",
        "bom_line_ids": [Command.create({"product_id": products[c].id, "product_qty": q}) for c, q in components],
    }
    if code == "SC-300":
        vals["subcontractor_ids"] = [Command.set(partners["V-SUB01"].ids)]
    else:
        vals["picking_type_id"] = my.manu_type_id.id
    bom = env["mrp.bom"].create(vals)
    if operation:
        wc = env["mrp.workcenter"].create({"name": operation, "code": operation.upper(), "costs_hour": rate, "time_efficiency": 100})
        env["mrp.routing.workcenter"].create({
            "name": operation, "bom_id": bom.id, "workcenter_id": wc.id,
            "time_mode": "manual", "time_cycle_manual": minutes,
        })
print("MASTER DATA", company.name, wh.name, my.name, products, flush=True)
