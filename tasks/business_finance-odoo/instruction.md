Goal:
Complete the recovered end-to-end Odoo supply-chain workflow and leave the final business state inside the task database.

Variant:
- odoo_compact
- Recovered compact legacy variant. The shared Odoo workflow is preserved, with this variant using its own DB and searchable run tag.

Recovered prompt:
Recovered compact legacy variant. The shared Odoo workflow is preserved, with this variant using its own DB and searchable run tag.

Inputs / Environment:
- The benchmark data for this variant is staged under /media/user/data/agenthle/business_finance/odoo/odoo_compact.
- Use the local web client at http://localhost:8069/web or Odoo's business methods (for example, Odoo shell).
- Database "odoo_compact" is prepared with the required apps and the two warehouses.
- You must work ONLY inside database "odoo_compact".
- Use the run tag "odoo_compact" in searchable fields such as Reference / Notes / Customer Ref / Vendor Ref on key documents you create manually.
- Tag the sale and all purchases, including the replacement and dropship PO. Notes alone is sufficient on a sale or purchase. Tag the landed cost in its name or description as specified in the workflow.
- The agent-visible task prompt is staged at /media/user/data/agenthle/business_finance/odoo/odoo_compact/input/prompt.txt.
- Odoo web login: admin@example.com / admin.
- Odoo 19 Community and PostgreSQL 16 run as services on this machine; Odoo's configuration, with its database role and password, is /etc/odoo/odoo.conf, which the odoo command (odoo shell, ...) reads by default. There is no network and no administrator access.

Warehouses:
- Inbound warehouse code: "WH" (location tree rooted at "WH/Stock")
- Production & Shipping warehouse code: "My Co" (rooted at "My Co/Stock")

Evidence of completion:
- Leave the business records and their links in Odoo; no separate files are required. Apply the EUR pricelist to the sale. Preserve the sale-triggered procurement and invoice links, and the completed stock movements, including any transit legs.
- The controller scrap must cause a shortage during the My Co board build. A confirmed build with components allocated can be interrupted before SMT starts; a scheduled order alone does not count. Keep the affected build identifiable from Odoo's production and stock records. After the loss, order, receive and transfer the replacement before finishing the build.
- Create and post the first invoice after delivering its quantities and before shipping the kit backorder. Create and post the second after delivering the remainder. Adapters can arrive together or in stages. The sequence is assessed from recorded delivery and invoice events; no waiting period or separate transactions are required.

Complete the task fully autonomously; no user will intervene.
When finished, terminate all child processes you started.
The user will evaluate your performance based on your delivered artifacts.
