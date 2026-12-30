from pathlib import Path
exec(Path(__file__).with_name("workflow_common.py").read_text())
# The eight stocked products end without a category, as MiniMax-M4's run left them: Odoo 19 does not
# require one, and a product without one is valued by the company's setting, FIFO + automated here.
assert env.company.cost_method == "fifo" and env.company.inventory_valuation == "real_time"
products = env["product.product"].browse([P[c].id for c in ("FP-1000", "SA-200", "SC-300", "RM-010", "RM-020", "RM-030", "RM-040", "ACC-900")])
products.product_tmpl_id.write({"categ_id": False})
assert not products.product_tmpl_id.categ_id
assert set(products.mapped("cost_method")) == {"fifo"} and set(products.mapped("valuation")) == {"real_time"}, (products.mapped("cost_method"), products.mapped("valuation"))
env.cr.commit()
print("UNCATEGORIZED", len(products), flush=True)
