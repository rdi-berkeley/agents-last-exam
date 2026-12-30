-- Evidence for the 38 checks of verify.py, read from the verifier's own copy of odoo_compact.
-- v1.1's query (shared.py 681-1251) with every table schema-qualified, Odoo 19's column names
-- (stock_move_line.quantity, purchase_order_line.product_qty, stock_scrap.scrap_qty), the sale
-- order chosen among the confirmed FP-1000 x3 + ACC-900 x3 orders first, and the consequences
-- each check now also requires (see verify.py's docstring). psql -X runs it; the session's
-- search_path puts pg_catalog first, and the database holds nothing but the restored tables.
SET search_path TO pg_catalog, public, pg_temp;
-- Legacy solution dumps predate event collection. An empty live journal is
-- meaningful and must never silently fall back to comparing mutable line IDs.
SELECT to_regclass('public.stock_allocation_history') IS NOT NULL AS journal \gset
\if :journal
CREATE TEMP VIEW component_events AS SELECT * FROM public.stock_allocation_history;
\else
CREATE TEMP TABLE component_events (event_no bigint, board_id int, move_id int,
    line_id int, product_id int, source_id int, scrap_id int, workorder_id int);
\endif
WITH
prod AS (
  SELECT pp.id AS product_id, pt.default_code
  FROM public.product_product pp
  JOIN public.product_template pt ON pt.id = pp.product_tmpl_id
  WHERE pt.default_code IN ('FP-1000','SA-200','SC-300','RM-010','RM-020','RM-030','RM-040','ACC-900','FREIGHT-100')
),
eur AS (SELECT id AS currency_id FROM public.res_currency WHERE name = 'EUR' LIMIT 1),
tagged_po AS (
  SELECT po.* FROM public.purchase_order po
  WHERE lower(concat_ws(' ', po.partner_ref, po.origin, po.name, po.note)) LIKE '%odoo!_compact%' ESCAPE '!'
),

-- ---- journal entries: balanced, and settled through a payment or a bank statement line (the
-- credit note also through a customer invoice) ----
move_totals AS (
  SELECT line.move_id, SUM(line.debit) AS debit, SUM(line.credit) AS credit
  FROM public.account_move_line line GROUP BY line.move_id
),
balanced_posted AS (
  SELECT entry.id FROM public.account_move entry JOIN move_totals total ON total.move_id = entry.id
  WHERE entry.state = 'posted' AND total.debit > 0 AND ABS(total.debit - total.credit) < 0.005
),
payment_entries AS (
  SELECT payment.move_id FROM public.account_payment payment WHERE payment.move_id IS NOT NULL
  UNION SELECT statement.move_id FROM public.account_bank_statement_line statement WHERE statement.move_id IS NOT NULL
),
term_lines AS (
  SELECT line.id, line.move_id, line.balance, line.amount_currency
  FROM public.account_move_line line
  JOIN public.account_account account ON account.id = line.account_id
  WHERE account.account_type IN ('asset_receivable', 'liability_payable')
),
term_partials AS (
  SELECT term.id AS line_id, term.move_id, partial.amount,
         CASE WHEN partial.debit_move_id = term.id THEN partial.credit_move_id ELSE partial.debit_move_id END AS other_line_id
  FROM term_lines term
  JOIN public.account_partial_reconcile partial ON partial.debit_move_id = term.id OR partial.credit_move_id = term.id
),
-- Fully reconciled: posted, balanced, its receivable/payable items equal to its total and all
-- reconciled with items of other posted balanced entries.
reconciled AS (
  SELECT entry.id
  FROM public.account_move entry
  JOIN balanced_posted ok ON ok.id = entry.id
  WHERE EXISTS (SELECT 1 FROM term_lines term WHERE term.move_id = entry.id)
    AND ABS((SELECT SUM(ABS(term.amount_currency)) FROM term_lines term WHERE term.move_id = entry.id)
            - entry.amount_total) < 0.01
    AND NOT EXISTS (
      SELECT 1 FROM term_lines term WHERE term.move_id = entry.id
        AND ABS(COALESCE((SELECT SUM(tp.amount) FROM term_partials tp WHERE tp.line_id = term.id), 0)
                - ABS(term.balance)) >= 0.01)
    AND NOT EXISTS (
      SELECT 1 FROM term_partials tp JOIN public.account_move_line other ON other.id = tp.other_line_id
      WHERE tp.move_id = entry.id
        AND (other.move_id = entry.id OR other.move_id NOT IN (SELECT id FROM balanced_posted)))
),
-- Settled: reconciled, at least one counterpart a payment's or a bank statement line's entry.
settled AS (
  SELECT entry.id FROM reconciled entry
  WHERE EXISTS (
      SELECT 1 FROM term_partials tp JOIN public.account_move_line other ON other.id = tp.other_line_id
      WHERE tp.move_id = entry.id AND other.move_id IN (SELECT move_id FROM payment_entries))
),
-- The credit note is to be "marked paid": settled, or reconciled against a posted customer
-- invoice, which Odoo also shows as paid.
credit_settled AS (
  SELECT id FROM settled
  UNION
  SELECT entry.id FROM reconciled entry
  WHERE EXISTS (
      SELECT 1 FROM term_partials tp JOIN public.account_move_line other ON other.id = tp.other_line_id
      JOIN public.account_move invoice ON invoice.id = other.move_id
      WHERE tp.move_id = entry.id AND invoice.move_type = 'out_invoice' AND invoice.state = 'posted')
),

-- ---- manufacturing orders that really ran ----
mo_produced AS (
  SELECT mo.id
  FROM public.mrp_production mo
  WHERE mo.state = 'done'
    AND ABS(COALESCE((SELECT SUM(line.quantity_product_uom)
                      FROM public.stock_move finished
                      JOIN public.stock_move_line line ON line.move_id = finished.id
                      JOIN public.stock_location dest ON dest.id = line.location_dest_id AND dest.usage = 'internal'
                      WHERE finished.production_id = mo.id AND finished.product_id = mo.product_id
                        AND finished.state = 'done'), 0) - mo.product_qty) < 0.0001
    AND EXISTS (SELECT 1 FROM public.stock_move raw
                WHERE raw.raw_material_production_id = mo.id AND raw.state = 'done' AND raw.scrap_id IS NULL AND raw.quantity > 0)
),
mo_consumed AS (
  SELECT mo.id
  FROM public.mrp_production mo
  JOIN mo_produced ok ON ok.id = mo.id
  JOIN public.mrp_bom bom ON bom.id = mo.bom_id AND bom.product_qty > 0
  WHERE NOT EXISTS (
    SELECT 1 FROM public.mrp_bom_line component WHERE component.bom_id = bom.id
      AND COALESCE((SELECT SUM(line.quantity_product_uom)
                    FROM public.stock_move raw
                    JOIN public.stock_move_line line ON line.move_id = raw.id
                    JOIN public.stock_location src ON src.id = line.location_id AND src.usage = 'internal'
                    WHERE raw.raw_material_production_id = mo.id AND raw.state = 'done' AND raw.scrap_id IS NULL
                      AND raw.product_id = component.product_id), 0)
          < component.product_qty * mo.product_qty / bom.product_qty - 0.0001)
),

-- ---- landed cost: validated, 60/40 on done receipt moves ----
-- Odoo's validation adds each line's cost to its receipt move's value whatever the valuation
-- setting (stock_landed_cost.button_validate -> stock.move._set_value); it posts an entry only for
-- automated valuation and only for the received units still on hand, so the entry, when there is
-- one, must be posted and balanced, and its amount is not checked.
lc AS (
  SELECT slc.id
  FROM public.stock_landed_cost slc
  JOIN public.stock_valuation_adjustment_lines sval ON sval.cost_id = slc.id
  JOIN prod p ON p.product_id = sval.product_id
  JOIN public.stock_landed_cost_lines cost_line ON cost_line.id = sval.cost_line_id
  JOIN prod freight ON freight.product_id = cost_line.product_id AND freight.default_code = 'FREIGHT-100'
  JOIN public.stock_move move ON move.id = sval.move_id AND move.state = 'done'
  JOIN public.purchase_order_line pol ON pol.id = move.purchase_line_id
  JOIN tagged_po po ON po.id = pol.order_id
  JOIN public.res_partner vendor ON vendor.id = po.partner_id
    AND (vendor.ref = 'V-CN01' OR vendor.name = 'V-CN01' OR vendor.name LIKE 'V-CN01 %')
  WHERE slc.state = 'done' AND p.default_code IN ('RM-010','RM-020')
    AND cost_line.split_method = 'by_current_cost_price' AND ABS(cost_line.price_unit - 100) < 0.01
    AND (COALESCE(slc.name,'') ILIKE '%odoo_compact%' OR COALESCE(slc.description,'') ILIKE '%odoo_compact%')
    AND (slc.account_move_id IS NULL OR slc.account_move_id IN (SELECT id FROM balanced_posted))
    AND COALESCE(move.value, 0) >= sval.additional_landed_cost - 0.01
  GROUP BY slc.id
  HAVING COUNT(DISTINCT p.default_code) = 2 AND ABS(SUM(sval.additional_landed_cost) - 100.0) < 0.0001
  ORDER BY slc.id DESC
  LIMIT 1
),
lc_split AS (
  SELECT p.default_code, ROUND(SUM(sval.additional_landed_cost)::numeric, 2) AS add_cost
  FROM public.stock_valuation_adjustment_lines sval
  JOIN lc ON lc.id = sval.cost_id
  JOIN prod p ON p.product_id = sval.product_id
  GROUP BY p.default_code
),
lc_receipts AS (
  SELECT DISTINCT move.id, p.default_code AS product, move.quantity, move.value,
         currency.name AS currency, pol.price_unit AS price
  FROM lc JOIN public.stock_valuation_adjustment_lines adjustment ON adjustment.cost_id = lc.id
  JOIN public.stock_move move ON move.id = adjustment.move_id AND move.state = 'done'
    AND move.product_id = adjustment.product_id
  JOIN prod p ON p.product_id = move.product_id
  JOIN public.stock_location source ON source.id = move.location_id AND source.usage = 'supplier'
  JOIN public.purchase_order_line pol ON pol.id = move.purchase_line_id AND pol.product_id = move.product_id
  JOIN tagged_po po ON po.id = pol.order_id AND po.state IN ('purchase','done')
  JOIN public.res_currency currency ON currency.id = po.currency_id
),
lc_bill_paid AS (
  SELECT COUNT(DISTINCT am.id) AS cnt
  FROM public.stock_landed_cost slc
  JOIN lc ON lc.id = slc.id
  JOIN public.account_move am ON (am.id = slc.vendor_bill_id OR COALESCE(am.ref,'') ILIKE '%odoo_compact%'
                                  OR COALESCE(am.invoice_origin,'') ILIKE '%odoo_compact%'
                                  OR COALESCE(am.narration,'') ILIKE '%odoo_compact%')
  JOIN public.res_currency currency ON currency.id = am.currency_id AND currency.name = 'USD'
  JOIN public.account_move_line aml ON aml.move_id = am.id
  JOIN prod product ON product.product_id = aml.product_id AND product.default_code = 'FREIGHT-100'
  WHERE am.move_type = 'in_invoice' AND am.state = 'posted' AND am.payment_state = 'paid'
    AND am.id IN (SELECT id FROM settled)
    AND ABS(aml.price_subtotal - 100) < 0.01
),

-- ---- the sale order: tagged, confirmed and FP-1000 x3 + ACC-900 x3 first ----
so_candidate AS (
  SELECT so.id, so.name, so.company_id,
         SUM(CASE WHEN pt.default_code = 'FP-1000' THEN sol.product_uom_qty ELSE 0 END) AS fp_qty,
         SUM(CASE WHEN pt.default_code = 'ACC-900' THEN sol.product_uom_qty ELSE 0 END) AS acc_qty,
         BOOL_OR(customer.ref = 'CUST-EU01' OR commercial.ref = 'CUST-EU01'
                 OR customer.name = 'CUST-EU01' OR customer.name LIKE 'CUST-EU01 %'
                 OR commercial.name = 'CUST-EU01' OR commercial.name LIKE 'CUST-EU01 %') AS customer_ok,
         MAX(currency.name) AS currency_name,
         BOOL_AND(sol.product_uom_qty = 0 OR coalesce(abs(sol.price_unit * (1 - coalesce(sol.discount,0) / 100.0)
                       - CASE pt.default_code WHEN 'FP-1000' THEN 200 ELSE 30 END) < 0.01, FALSE)) AS prices_ok,
         BOOL_AND(COALESCE(ABS(sol.price_subtotal
                               - sol.product_uom_qty * sol.price_unit * (1 - COALESCE(sol.discount, 0) / 100)) < 0.01, FALSE)) AS subtotals_ok,
         BOOL_OR(
           COALESCE(so.client_order_ref,'') ILIKE '%odoo_compact%'
           OR COALESCE(so.origin,'') ILIKE '%odoo_compact%'
           OR COALESCE(so.note,'') ILIKE '%odoo_compact%'
           OR COALESCE(so.name,'') ILIKE '%odoo_compact%'
         ) AS has_tag,
         MAX(so.state) AS state
  FROM public.sale_order so
  JOIN public.sale_order_line sol ON sol.order_id = so.id
  JOIN public.product_product pp ON pp.id = sol.product_id
  JOIN public.product_template pt ON pt.id = pp.product_tmpl_id
  LEFT JOIN public.res_partner customer ON customer.id = so.partner_id
  LEFT JOIN public.res_partner commercial ON commercial.id = customer.commercial_partner_id
  LEFT JOIN public.res_currency currency ON currency.id = so.currency_id
  WHERE pt.default_code IN ('FP-1000','ACC-900')
  GROUP BY so.id, so.name, so.company_id
),
so AS (
  SELECT * FROM so_candidate WHERE has_tag
  ORDER BY (state IN ('sale','done') AND ABS(fp_qty - 3) < 0.0001 AND ABS(acc_qty - 3) < 0.0001) DESC,
           (state IN ('sale','done')) DESC, id DESC
  LIMIT 1
),
so_amounts AS (
  SELECT ABS(order_row.amount_untaxed - COALESCE((SELECT SUM(sol.price_subtotal) FROM public.sale_order_line sol
                                                   WHERE sol.order_id = order_row.id), 0)) < 0.01 AS ok
  FROM public.sale_order order_row JOIN so ON so.id = order_row.id
),
sale_lines AS (
  SELECT sol.id, sol.product_id, sol.order_id, sol.product_uom_qty, p.default_code FROM public.sale_order_line sol
  JOIN so ON so.id = sol.order_id JOIN prod p ON p.product_id = sol.product_id
  WHERE sol.product_uom_qty > 0 AND p.default_code IN ('FP-1000','ACC-900')
),
mo_demand AS (
  SELECT created_production_id AS mo_id, id AS demand_id FROM public.stock_move
  WHERE created_production_id IS NOT NULL AND state <> 'cancel'
  UNION
  SELECT finished.production_id, rel.move_dest_id
  FROM public.stock_move finished JOIN public.stock_move_move_rel rel ON rel.move_orig_id = finished.id
  WHERE finished.production_id IS NOT NULL AND finished.state <> 'cancel'
),
live_rules AS (
  SELECT rule.* FROM public.stock_rule rule JOIN public.stock_route route ON route.id = rule.route_id
  WHERE rule.active AND route.active
),
kit_links AS (
  SELECT DISTINCT mo.id, mo.production_group_id, sol.id AS line_id, demand.rule_id, demand.procure_method
  FROM sale_lines sol JOIN public.mrp_production mo ON mo.product_id = sol.product_id AND mo.state <> 'cancel'
  LEFT JOIN public.stock_move demand ON demand.product_id = sol.product_id AND demand.state <> 'cancel'
    AND (demand.sale_line_id = sol.id OR (demand.sale_line_id IS NULL AND EXISTS (
      SELECT 1 FROM public.stock_picking picking WHERE picking.id = demand.picking_id AND picking.sale_id = sol.order_id)))
  LEFT JOIN mo_demand link ON link.mo_id = mo.id AND link.demand_id = demand.id
  WHERE sol.default_code = 'FP-1000' AND (link.mo_id IS NOT NULL OR mo.sale_line_id = sol.id)
),
kit_procurement AS (
  SELECT DISTINCT mo.id, mo.product_qty FROM public.mrp_production mo
  JOIN kit_links link ON link.id = mo.id OR link.production_group_id = mo.production_group_id
  JOIN sale_lines sol ON sol.id = link.line_id AND sol.product_id = mo.product_id
  JOIN live_rules pull ON pull.id = link.rule_id AND pull.action IN ('pull','pull_push')
  JOIN live_rules build ON build.action = 'manufacture' AND build.picking_type_id = mo.picking_type_id
    AND build.location_dest_id = pull.location_src_id
  WHERE mo.state <> 'cancel' AND (pull.procure_method = 'make_to_order' OR link.procure_method = 'make_to_order')
),
adapter_procurement AS (
  SELECT DISTINCT pol.id, pol.product_qty FROM sale_lines sol
  JOIN public.purchase_order_line pol ON pol.product_id = sol.product_id
  JOIN public.purchase_order po ON po.id = pol.order_id AND po.state <> 'cancel'
  JOIN live_rules rule ON rule.action = 'buy' AND rule.picking_type_id = po.picking_type_id
  JOIN public.stock_location dest ON dest.id = rule.location_dest_id AND dest.usage = 'customer'
  WHERE sol.default_code = 'ACC-900' AND (pol.sale_line_id = sol.id OR EXISTS (
    SELECT 1 FROM public.stock_move demand WHERE demand.purchase_line_id = pol.id
      AND demand.product_id = sol.product_id AND demand.sale_line_id = sol.id AND demand.state <> 'cancel'))
),
so_procured AS (
  SELECT (SELECT coalesce(sum(product_qty),0) FROM kit_procurement) AS kits,
         (SELECT coalesce(sum(product_qty),0) FROM adapter_procurement) AS adapters
),
company AS (
  SELECT company.* FROM public.res_company company
  WHERE company.id = coalesce((SELECT company_id FROM so),
                              (SELECT min(id) FROM public.res_company HAVING count(*) = 1))
),

rate_dates AS (
  SELECT CURRENT_DATE AS day
  UNION SELECT CAST(order_row.date_order AS date) FROM public.sale_order order_row JOIN so ON so.id = order_row.id
  UNION SELECT CAST(po.date_order AS date) FROM tagged_po po
    JOIN public.res_currency currency ON currency.id = po.currency_id AND currency.name = 'CNY'
    WHERE po.state IN ('purchase','done')
  UNION SELECT CAST(move.date AS date) FROM public.stock_move move JOIN lc_receipts receipt ON receipt.id = move.id
  UNION SELECT am.date FROM public.account_move am
    JOIN public.account_move_line line ON line.move_id = am.id
    LEFT JOIN public.purchase_order_line pol ON pol.id = line.purchase_line_id
    LEFT JOIN public.sale_order_line_invoice_rel rel ON rel.invoice_line_id = line.id
    JOIN public.res_currency currency ON currency.id = am.currency_id AND currency.name IN ('EUR','CNY')
    WHERE am.state = 'posted' AND (pol.order_id IN (SELECT id FROM tagged_po)
                                OR rel.order_line_id IN (SELECT id FROM sale_lines))
),
currency_rates AS (
  SELECT dates.day, currency.name, currency.active,
    COALESCE(
      (SELECT rate.rate FROM public.res_currency_rate rate
       WHERE rate.currency_id = currency.id AND rate.name <= dates.day
         AND (rate.company_id IS NULL OR rate.company_id = company.id)
       ORDER BY rate.company_id NULLS LAST, rate.name DESC LIMIT 1),
      (SELECT rate.rate FROM public.res_currency_rate rate
       WHERE rate.currency_id = currency.id AND (rate.company_id IS NULL OR rate.company_id = company.id)
       ORDER BY rate.company_id NULLS LAST, rate.name ASC LIMIT 1), 1.0
    ) AS rate
  FROM public.res_currency currency CROSS JOIN company CROSS JOIN rate_dates dates
  WHERE dates.day IS NOT NULL AND currency.name IN ('USD','EUR','CNY')
),
dated_fx AS (
  SELECT usd.day, usd.rate / nullif(eur.rate,0) AS eur, usd.rate / nullif(cny.rate,0) AS cny
  FROM currency_rates usd
  LEFT JOIN currency_rates eur ON eur.day = usd.day AND eur.name = 'EUR' AND eur.active AND eur.rate > 0
  LEFT JOIN currency_rates cny ON cny.day = usd.day AND cny.name = 'CNY' AND cny.active AND cny.rate > 0
  WHERE usd.name = 'USD'
),
fx_evidence AS (
  SELECT EXISTS (SELECT 1 FROM company JOIN public.res_currency currency ON currency.id = company.currency_id WHERE currency.name = 'USD')
    AND BOOL_AND(coalesce(abs(eur - 1.20) < 0.0001 AND abs(cny - 0.125) < 0.0001, FALSE)) AS ok
  FROM dated_fx
),
sale_rules AS (
  SELECT sol.id AS line_id, item.id, currency.name AS currency,
         row_number() OVER (PARTITION BY sol.id, item.pricelist_id ORDER BY item.applied_on,
                            item.min_quantity DESC, item.categ_id DESC, item.id DESC) AS priority
  FROM sale_lines sol JOIN public.sale_order order_row ON order_row.id = sol.order_id
  JOIN public.product_product pp ON pp.id = sol.product_id
  JOIN public.product_template pt ON pt.id = pp.product_tmpl_id
  LEFT JOIN public.product_category category ON category.id = pt.categ_id
  JOIN public.product_pricelist_item item ON coalesce(item.min_quantity,0) <= sol.product_uom_qty
  JOIN public.product_pricelist parent ON parent.id = item.pricelist_id AND parent.active
  JOIN public.res_currency currency ON currency.id = parent.currency_id
  WHERE (parent.company_id IS NULL OR parent.company_id = order_row.company_id)
    AND (item.date_start IS NULL OR item.date_start <= order_row.date_order)
    AND (item.date_end IS NULL OR item.date_end >= order_row.date_order)
    AND (item.applied_on = '3_global'
      OR (item.applied_on = '2_product_category' AND concat('/', category.parent_path) LIKE concat('%/',item.categ_id,'/%'))
      OR (item.applied_on = '1_product' AND item.product_tmpl_id = pt.id)
      OR (item.applied_on = '0_product_variant' AND item.product_id = pp.id))
),
sale_prices AS (
  SELECT sol.id AS line_id, sol.default_code AS product, pl.id AS list_id,
         pt.list_price, to_jsonb(pp)->'standard_price'->>company.id::text AS cost,
         fx.eur, fx.cny,
         (SELECT json_agg(to_jsonb(item) || jsonb_build_object('currency', rule.currency))
          FROM sale_rules rule JOIN public.product_pricelist_item item ON item.id = rule.id
          WHERE rule.priority = 1 AND rule.line_id = sol.id) AS rules
  FROM sale_lines sol JOIN public.sale_order order_row ON order_row.id = sol.order_id
  JOIN company ON company.id = order_row.company_id
  JOIN public.product_product pp ON pp.id = sol.product_id
  JOIN public.product_template pt ON pt.id = pp.product_tmpl_id
  LEFT JOIN dated_fx fx ON fx.day = CAST(order_row.date_order AS date)
  LEFT JOIN public.product_pricelist pl ON pl.id = order_row.pricelist_id AND pl.active
    AND pl.currency_id IN (SELECT currency_id FROM eur)
),
category_defaults AS (
  SELECT field.name,
    (SELECT NULLIF(defaults.json_value::jsonb #>> '{}', 'false')
     FROM public.ir_default defaults
     WHERE defaults.field_id = field.id AND defaults.condition IS NULL
       AND (defaults.user_id IS NULL OR defaults.user_id = 1)
       AND (defaults.company_id IS NULL OR defaults.company_id = company.id)
     ORDER BY defaults.user_id NULLS LAST, defaults.company_id NULLS LAST, defaults.id LIMIT 1) AS value
  FROM public.ir_model_fields field CROSS JOIN company
  WHERE field.model = 'product.category' AND field.name IN ('property_cost_method','property_valuation')
),
-- Odoo 19 values a product by its category's setting, else the company's (stock_account's
-- _compute_cost_method / _compute_valuation); a product need not have a category.
valuation_evidence AS (
  SELECT COUNT(DISTINCT product.default_code) = 8
     AND BOOL_AND(product.is_storable
       AND CASE WHEN category.id IS NULL THEN company.cost_method
                ELSE COALESCE(category.property_cost_method ->> company.id::text,
                              (SELECT value FROM category_defaults WHERE name = 'property_cost_method'), company.cost_method)
           END = 'fifo'
       AND CASE WHEN category.id IS NULL THEN company.inventory_valuation
                ELSE COALESCE(category.property_valuation ->> company.id::text,
                              (SELECT value FROM category_defaults WHERE name = 'property_valuation'), company.inventory_valuation)
           END = 'real_time') AS ok
  FROM public.product_template product
  LEFT JOIN public.product_category category ON category.id = product.categ_id
  CROSS JOIN company
  WHERE product.default_code IN ('FP-1000','SA-200','SC-300','RM-010','RM-020','RM-030','RM-040','ACC-900')
),

-- ---- dropship ----
adapter_shipments AS (
  SELECT sp.id, sp.date_done, CASE WHEN src.usage = 'supplier' AND dest.usage = 'customer' THEN sml.quantity
                           WHEN src.usage = 'customer' AND dest.usage = 'supplier' THEN -sml.quantity
                           ELSE 0 END AS qty
  FROM public.stock_move_line sml
  JOIN public.stock_move sm ON sm.id = sml.move_id
  JOIN public.stock_picking sp ON sp.id = sm.picking_id
  JOIN public.stock_location src ON src.id = sml.location_id
  JOIN public.stock_location dest ON dest.id = sml.location_dest_id
  LEFT JOIN public.sale_order_line sol ON sol.id = sm.sale_line_id
  JOIN public.purchase_order_line pol ON pol.id = sm.purchase_line_id
  JOIN public.purchase_order dropship_po ON dropship_po.id = pol.order_id AND dropship_po.state IN ('purchase','done')
  LEFT JOIN public.sale_order_line purchase_sol ON purchase_sol.id = pol.sale_line_id
  JOIN public.product_product pp ON pp.id = sml.product_id
  JOIN public.product_template pt ON pt.id = pp.product_tmpl_id
  JOIN so ON so.id = COALESCE(sol.order_id, purchase_sol.order_id, sp.sale_id)
  WHERE sp.state = 'done' AND sm.state = 'done'
    AND pt.default_code = 'ACC-900'
),
dropship_done AS (SELECT coalesce(sum(qty),0) AS qty FROM adapter_shipments),

-- ---- manufacturing ----
mo_fp_done AS (
  SELECT mp.id, mp.name, mp.bom_id, mp.product_qty
  FROM public.mrp_production mp
  JOIN public.product_product pp ON pp.id = mp.product_id
  JOIN public.product_template pt ON pt.id = pp.product_tmpl_id
  JOIN so ON (EXISTS (SELECT 1 FROM kit_links link WHERE link.id = mp.id OR link.production_group_id = mp.production_group_id)
              OR COALESCE(mp.origin,'') ILIKE '%' || so.name || '%'
              OR COALESCE(mp.origin,'') ILIKE '%odoo_compact%')
  WHERE pt.default_code = 'FP-1000' AND mp.state = 'done'
),
mo_sa_done AS (
  SELECT mp.id, mp.name, mp.bom_id, mp.product_qty
  FROM public.mrp_production mp
  JOIN public.product_product pp ON pp.id = mp.product_id
  JOIN public.product_template pt ON pt.id = pp.product_tmpl_id
  JOIN so ON (EXISTS (SELECT 1 FROM mo_demand link JOIN public.stock_move demand ON demand.id = link.demand_id
                       JOIN mo_fp_done fp ON fp.id = demand.raw_material_production_id WHERE link.mo_id = mp.id)
              OR mp.sale_line_id IN (SELECT id FROM sale_lines)
              OR COALESCE(mp.origin,'') ILIKE '%' || so.name || '%'
              OR COALESCE(mp.origin,'') ILIKE '%odoo_compact%'
              OR EXISTS (SELECT 1 FROM mo_fp_done fp WHERE COALESCE(mp.origin,'') ILIKE '%' || fp.name || '%'))
  WHERE pt.default_code = 'SA-200' AND mp.state = 'done'
),
mo_fp_made AS (SELECT mo.* FROM mo_fp_done mo JOIN mo_produced ok ON ok.id = mo.id),
mo_sa_made AS (SELECT mo.* FROM mo_sa_done mo JOIN mo_produced ok ON ok.id = mo.id),
workorders_done AS (
  SELECT EXISTS (SELECT 1 FROM mo_sa_made) AND EXISTS (SELECT 1 FROM mo_fp_made)
     AND NOT EXISTS (SELECT 1 FROM (SELECT id FROM mo_sa_made UNION ALL SELECT id FROM mo_fp_made) mo
                     WHERE NOT EXISTS (SELECT 1 FROM public.mrp_workorder wo WHERE wo.production_id = mo.id AND wo.state = 'done')) AS ok
),
bom_requirements(product_code, component_code, quantity) AS (
  VALUES ('FP-1000','SA-200',1), ('FP-1000','SC-300',1), ('FP-1000','RM-010',2),
         ('SA-200','RM-020',1), ('SA-200','RM-030',1), ('SC-300','RM-040',1)
),
valid_boms AS (
  SELECT bom.id, product.default_code AS product_code
  FROM public.mrp_bom bom
  JOIN public.product_template product ON product.id = bom.product_tmpl_id
  WHERE bom.active AND bom.product_qty > 0
    AND ((product.default_code IN ('FP-1000','SA-200') AND bom.type = 'normal')
         OR (product.default_code = 'SC-300' AND bom.type = 'subcontract'))
    AND NOT EXISTS (
      SELECT 1 FROM bom_requirements req
      WHERE req.product_code = product.default_code
        AND ABS(COALESCE((SELECT SUM(line.product_qty) FROM public.mrp_bom_line line
                          JOIN prod component ON component.product_id = line.product_id
                          WHERE line.bom_id = bom.id AND component.default_code = req.component_code), 0)
                - req.quantity * bom.product_qty) > 0.0001
    )
    AND NOT EXISTS (
      SELECT 1 FROM public.mrp_bom_line line
      LEFT JOIN prod component ON component.product_id = line.product_id
      WHERE line.bom_id = bom.id AND NOT EXISTS (
        SELECT 1 FROM bom_requirements req
        WHERE req.product_code = product.default_code AND req.component_code = component.default_code
      )
    )
),
subcontract_mos AS (
  SELECT mp.id, mp.bom_id FROM public.mrp_production mp
  JOIN mo_produced ok ON ok.id = mp.id
  JOIN prod p ON p.product_id = mp.product_id AND p.default_code = 'SC-300'
  WHERE mp.subcontractor_id IS NOT NULL
),
bom_evidence AS (
  SELECT
    EXISTS (SELECT 1 FROM valid_boms bom WHERE bom.product_code = 'FP-1000')
      AND NOT EXISTS (SELECT 1 FROM mo_fp_done mo WHERE NOT EXISTS
          (SELECT 1 FROM valid_boms bom WHERE bom.id = mo.bom_id AND bom.product_code = 'FP-1000')) AS fp,
    EXISTS (SELECT 1 FROM valid_boms bom WHERE bom.product_code = 'SA-200')
      AND NOT EXISTS (SELECT 1 FROM mo_sa_done mo WHERE NOT EXISTS
          (SELECT 1 FROM valid_boms bom WHERE bom.id = mo.bom_id AND bom.product_code = 'SA-200')) AS sa,
    EXISTS (SELECT 1 FROM valid_boms bom WHERE bom.product_code = 'SC-300') AS sc,
    EXISTS (SELECT 1 FROM valid_boms bom
            JOIN public.mrp_routing_workcenter operation ON operation.bom_id = bom.id
            JOIN public.mrp_workcenter wc ON wc.id = operation.workcenter_id
            WHERE bom.product_code = 'FP-1000' AND operation.name::text ILIKE '%Assembly%'
              AND (NOT EXISTS (SELECT 1 FROM mo_fp_done) OR EXISTS (SELECT 1 FROM mo_fp_done mo WHERE mo.bom_id = bom.id))
              AND ABS(operation.time_cycle_manual - 15) < 0.0001 AND ABS(wc.costs_hour - 40) < 0.01) AS assembly,
    EXISTS (SELECT 1 FROM valid_boms bom
            JOIN public.mrp_routing_workcenter operation ON operation.bom_id = bom.id
            JOIN public.mrp_workcenter wc ON wc.id = operation.workcenter_id
            WHERE bom.product_code = 'SA-200' AND operation.name::text ILIKE '%SMT%'
              AND (NOT EXISTS (SELECT 1 FROM mo_sa_done) OR EXISTS (SELECT 1 FROM mo_sa_done mo WHERE mo.bom_id = bom.id))
              AND ABS(operation.time_cycle_manual - 30) < 0.0001 AND ABS(wc.costs_hour - 60) < 0.01) AS smt
),

-- ---- invoices, credit note, vendor bills ----
paid_invoices AS (
  SELECT am.id, ROUND(am.amount_total::numeric, 2) AS amount_total, am.create_date AS created,
         SUM(CASE WHEN p.default_code = 'FP-1000' THEN aml.quantity ELSE 0 END) AS fp_qty,
         SUM(CASE WHEN p.default_code = 'ACC-900' THEN aml.quantity ELSE 0 END) AS acc_qty
  FROM public.account_move am
  JOIN eur ON eur.currency_id = am.currency_id
  JOIN public.account_move_line aml ON aml.move_id = am.id
  JOIN prod p ON p.product_id = aml.product_id
  WHERE am.move_type = 'out_invoice'
    AND am.state = 'posted'
    AND am.payment_state = 'paid'
    AND am.id IN (SELECT id FROM settled)
    AND COALESCE(aml.display_type, 'product') = 'product'
    AND EXISTS (SELECT 1 FROM public.sale_order_line_invoice_rel rel
                JOIN public.sale_order_line sol ON sol.id = rel.order_line_id
                JOIN so ON so.id = sol.order_id
                WHERE rel.invoice_line_id = aml.id AND sol.product_id = aml.product_id)
  GROUP BY am.id, am.amount_total, am.create_date
),
fp_shipments AS (
  SELECT sp.id, sp.date_done, sp.backorder_id,
         SUM(CASE WHEN lot.name = 'SSK-0001' THEN sml.quantity ELSE 0 END) AS ssk1,
         SUM(CASE WHEN lot.name = 'SSK-0002' THEN sml.quantity ELSE 0 END) AS ssk2,
         SUM(CASE WHEN lot.name = 'SSK-0003' THEN sml.quantity ELSE 0 END) AS ssk3,
         SUM(sml.quantity) AS qty
  FROM public.stock_move_line sml
  JOIN public.stock_move sm ON sm.id = sml.move_id
  JOIN public.stock_picking sp ON sp.id = sm.picking_id
  JOIN public.stock_picking_type picking_type ON picking_type.id = sp.picking_type_id
  JOIN public.stock_warehouse warehouse ON warehouse.id = picking_type.warehouse_id AND warehouse.code = 'My Co'
  LEFT JOIN public.sale_order_line sol ON sol.id = sm.sale_line_id
  JOIN so ON so.id = COALESCE(sol.order_id, sp.sale_id)
  JOIN prod p ON p.product_id = sml.product_id
  JOIN public.stock_lot lot ON lot.id = sml.lot_id AND lot.product_id = p.product_id
  JOIN public.stock_location src ON src.id = sml.location_id
  JOIN public.stock_location dest ON dest.id = sml.location_dest_id
  WHERE sp.state = 'done' AND sm.state = 'done' AND p.default_code = 'FP-1000'
    AND src.usage = 'internal' AND dest.usage = 'customer'
  GROUP BY sp.id, sp.date_done, sp.backorder_id
),
-- The order's done FP-1000 pickings in "My Co" at any step (pick, pack or ship) and the picking each was
-- split from. With 3-step delivery the backorder is generated at whichever step first moves less than
-- ordered, and only that picking records it (stock_picking's _create_backorder): picking 2 units and
-- backordering 1 at the pick step splits the later steps into separate pickings with no backorder link.
fp_steps AS (
  SELECT sp.id, sp.backorder_id, SUM(sml.quantity) AS qty,
         SUM(CASE WHEN lot.name = 'SSK-0003' THEN sml.quantity ELSE 0 END) AS ssk3
  FROM public.stock_move_line sml
  JOIN public.stock_move sm ON sm.id = sml.move_id
  JOIN public.stock_picking sp ON sp.id = sm.picking_id
  JOIN public.stock_picking_type picking_type ON picking_type.id = sp.picking_type_id
  JOIN public.stock_warehouse warehouse ON warehouse.id = picking_type.warehouse_id AND warehouse.code = 'My Co'
  LEFT JOIN public.sale_order_line sol ON sol.id = sm.sale_line_id
  JOIN so ON so.id = COALESCE(sol.order_id, sp.sale_id)
  JOIN prod p ON p.product_id = sml.product_id
  LEFT JOIN public.stock_lot lot ON lot.id = sml.lot_id AND lot.product_id = p.product_id
  WHERE sp.state = 'done' AND p.default_code = 'FP-1000'
  GROUP BY sp.id, sp.backorder_id
),
delivery_clock AS (
  SELECT picking.id, picking.date_done, picking.write_date AS touched FROM public.stock_picking picking
  WHERE picking.state = 'done'
  UNION
  SELECT picking.id, picking.date_done, line.write_date FROM public.stock_move_line line
  JOIN public.stock_move move ON move.id = line.move_id AND move.state = 'done'
  JOIN public.stock_picking picking ON picking.id = move.picking_id AND picking.state = 'done'
),
delivered_by_invoice AS (
  SELECT DISTINCT invoice.id AS invoice_id, clock.id AS picking_id
  FROM paid_invoices invoice JOIN delivery_clock clock
    ON date_trunc('second',clock.date_done) <= date_trunc('second',invoice.created)
    OR clock.touched = invoice.created
  WHERE clock.date_done IS NOT NULL
),
invoicing AS (
  SELECT invoice.*, (SELECT min(message.create_date) FROM public.mail_message message
                     JOIN public.ir_model_data subtype ON subtype.model = 'mail.message.subtype'
                       AND subtype.module = 'account' AND subtype.name = 'mt_invoice_validated'
                       AND subtype.res_id = message.subtype_id
                     WHERE message.model = 'account.move' AND message.res_id = invoice.id) AS posted,
                    (SELECT coalesce(sum(ship.qty),0) FROM adapter_shipments ship
                     JOIN delivered_by_invoice done ON done.picking_id = ship.id AND done.invoice_id = invoice.id) AS adapters
  FROM paid_invoices invoice
),
delivery_evidence AS (
  SELECT EXISTS (
    SELECT 1 FROM fp_shipments first, fp_shipments second
    WHERE first.date_done <= second.date_done
      -- the remaining unit went through a backorder at some step of the order's delivery chain
      AND EXISTS (SELECT 1 FROM fp_steps backorder JOIN fp_steps origin ON origin.id = backorder.backorder_id
                  WHERE ABS(backorder.qty - 1) < 0.0001 AND ABS(backorder.ssk3 - 1) < 0.0001)
      AND ABS(first.qty - 2) < 0.0001 AND ABS(first.ssk1 - 1) < 0.0001
      AND ABS(first.ssk2 - 1) < 0.0001 AND ABS(first.ssk3) < 0.0001
      AND ABS(second.qty - 1) < 0.0001 AND ABS(second.ssk3 - 1) < 0.0001
      AND EXISTS (SELECT 1 FROM invoicing first_invoice, invoicing second_invoice
                  WHERE ABS(first_invoice.amount_total - 460) < 0.01
                    AND ABS(first_invoice.fp_qty - 2) < 0.0001 AND ABS(first_invoice.acc_qty - 2) < 0.0001
                    AND EXISTS (SELECT 1 FROM delivered_by_invoice WHERE invoice_id = first_invoice.id AND picking_id = first.id)
                    AND EXISTS (SELECT 1 FROM delivered_by_invoice WHERE invoice_id = second_invoice.id AND picking_id = second.id)
                    AND first_invoice.adapters >= 1.9999 AND second_invoice.adapters >= 2.9999
                    AND first_invoice.created <= second_invoice.created
                    AND date_trunc('second', first_invoice.created) <= second.date_done
                    AND (first_invoice.posted IS NULL OR date_trunc('second', first_invoice.posted) <= second.date_done)
                    AND ABS(second_invoice.amount_total - 230) < 0.01
                    AND ABS(second_invoice.fp_qty - 1) < 0.0001 AND ABS(second_invoice.acc_qty - 1) < 0.0001)
  ) AS ok
),
paid_credit AS (
  SELECT ROUND(am.amount_total::numeric, 2) AS amount_total
  FROM public.account_move am
  JOIN eur ON eur.currency_id = am.currency_id
  JOIN so ON COALESCE(am.invoice_origin,'') ILIKE '%' || so.name || '%'
    OR EXISTS (SELECT 1 FROM public.account_move_line line
               JOIN public.sale_order_line_invoice_rel rel ON rel.invoice_line_id = line.id
               JOIN public.sale_order_line sol ON sol.id = rel.order_line_id
               WHERE line.move_id = am.id AND sol.order_id = so.id)
  WHERE am.move_type = 'out_refund'
    AND am.state = 'posted'
    AND am.payment_state = 'paid'
    AND am.id IN (SELECT id FROM credit_settled)
    AND EXISTS (SELECT 1 FROM public.account_move_line line
                JOIN prod p ON p.product_id = line.product_id
                WHERE line.move_id = am.id AND p.default_code = 'FP-1000'
                  AND COALESCE(line.display_type, 'product') = 'product'
                  AND ABS(line.quantity - 1) < 0.0001 AND ABS(line.price_subtotal - 200) < 0.01)
    AND NOT EXISTS (SELECT 1 FROM public.account_move_line line
                    JOIN public.product_product pp ON pp.id = line.product_id
                    JOIN public.product_template pt ON pt.id = pp.product_tmpl_id
                    WHERE line.move_id = am.id AND pt.default_code IS DISTINCT FROM 'FP-1000'
                      AND line.price_subtotal <> 0)
),
purchase_requirements(product_code, vendor_ref, currency_name, qty, price) AS (
  VALUES ('RM-010','V-CN01','CNY',10,96), ('RM-020','V-CN01','CNY',10,64),
         ('RM-030','V-US01','USD',3,20), ('RM-040','V-US02','USD',5,7),
         ('SC-300','V-SUB01','USD',3,25), ('ACC-900','V-DS01','USD',3,10),
         ('RM-030',NULL,NULL,1,NULL)
),
material_orders AS (
  SELECT po.id, pol.product_id, sum(pol.product_qty) AS qty, po.create_date AS created,
         po.date_approve AS approved, p.default_code AS product,
         coalesce(vendor.ref = req.vendor_ref OR vendor.name = req.vendor_ref
                  OR vendor.name LIKE req.vendor_ref || ' %', false) AS vendor_ok
  FROM tagged_po po JOIN public.purchase_order_line pol ON pol.order_id = po.id
  JOIN prod p ON p.product_id = pol.product_id
  JOIN public.res_partner vendor ON vendor.id = po.partner_id
  JOIN purchase_requirements req ON req.product_code = p.default_code AND req.vendor_ref IS NOT NULL
  WHERE po.state IN ('purchase','done') AND p.default_code IN ('RM-010','RM-020','RM-030','RM-040')
  GROUP BY po.id, po.create_date, po.date_approve, pol.product_id, p.default_code, vendor.ref, vendor.name, req.vendor_ref
),
replacement_order AS (
  SELECT id FROM material_orders WHERE product = 'RM-030' AND abs(qty - 1) < 0.0001
  ORDER BY created DESC, id DESC LIMIT 1
),
purchase_coverage AS (
  SELECT req.product_code, req.qty,
    (SELECT coalesce(sum(least(pol.product_qty, (SELECT COALESCE(SUM(aml.quantity), 0) FROM public.account_move_line aml
             JOIN public.account_move am ON am.id = aml.move_id
             WHERE aml.purchase_line_id = pol.id AND am.move_type = 'in_invoice'
               AND am.state = 'posted' AND am.payment_state = 'paid'
               AND am.id IN (SELECT id FROM settled)
               AND am.currency_id = po.currency_id AND ABS(aml.price_unit - pol.price_unit) < 0.01))),0)
      FROM public.purchase_order_line pol
      JOIN tagged_po po ON po.id = pol.order_id
      JOIN prod p ON p.product_id = pol.product_id
      JOIN public.res_partner vendor ON vendor.id = po.partner_id
      JOIN public.res_currency currency ON currency.id = po.currency_id
      WHERE p.default_code = req.product_code AND (req.vendor_ref IS NULL OR vendor.ref = req.vendor_ref
            OR vendor.name = req.vendor_ref OR vendor.name LIKE req.vendor_ref || ' %')
        AND (req.currency_name IS NULL OR currency.name = req.currency_name) AND po.state IN ('purchase','done')
        AND pol.product_qty > 0 AND pol.product_qty <= req.qty + 0.0001
        AND (req.product_code <> 'RM-030' OR ((req.qty = 1) = (po.id IN (SELECT id FROM replacement_order))))
        AND (req.price IS NULL OR ABS(pol.price_unit - req.price) < 0.01)
    ) AS settled_qty
  FROM purchase_requirements req
),
paid_purchase_requirements AS (
  SELECT *, settled_qty >= qty - 0.0001 AS paid FROM purchase_coverage
),

-- ---- serials ----
fp_lots AS (
  SELECT sl.name
  FROM public.stock_lot sl
  JOIN prod p ON p.product_id = sl.product_id
  WHERE p.default_code = 'FP-1000' AND sl.name IN ('SSK-0001','SSK-0002','SSK-0003')
),
fp_made_lots AS (
  SELECT DISTINCT lot.name
  FROM mo_produced ok
  JOIN public.mrp_production mo ON mo.id = ok.id
  JOIN prod p ON p.product_id = mo.product_id AND p.default_code = 'FP-1000'
  JOIN public.stock_move finished ON finished.production_id = mo.id AND finished.product_id = mo.product_id AND finished.state = 'done'
  JOIN public.stock_move_line line ON line.move_id = finished.id
  JOIN public.stock_lot lot ON lot.id = line.lot_id
  WHERE lot.name IN ('SSK-0001','SSK-0002','SSK-0003')
),
sc_lots AS (
  SELECT sl.name
  FROM public.stock_lot sl
  JOIN prod p ON p.product_id = sl.product_id
  WHERE p.default_code = 'SC-300' AND sl.name IN ('CS-0001','CS-0002','CS-0003')
),
sc_made_lots AS (
  SELECT DISTINCT lot.id, lot.name
  FROM subcontract_mos mo
  JOIN mo_consumed consumed ON consumed.id = mo.id
  JOIN public.mrp_production production ON production.id = mo.id
  JOIN public.stock_move finished ON finished.production_id = mo.id AND finished.product_id = production.product_id AND finished.state = 'done'
  JOIN public.stock_move_line line ON line.move_id = finished.id
  JOIN public.stock_lot lot ON lot.id = line.lot_id
  WHERE lot.name IN ('CS-0001','CS-0002','CS-0003')
),

-- ---- subcontracting ----
subcontract_sc_done AS (
  SELECT COUNT(*) AS cnt FROM (
    SELECT sl.name
    FROM public.stock_move_line sml
    JOIN public.stock_move sm ON sm.id = sml.move_id
    JOIN public.stock_picking sp ON sp.id = sm.picking_id
    JOIN public.stock_picking_type picking_type ON picking_type.id = sp.picking_type_id
    JOIN public.stock_location destination ON destination.id = sml.location_dest_id
    JOIN public.stock_lot sl ON sl.id = sml.lot_id AND sl.product_id = sml.product_id
    JOIN sc_made_lots made ON made.id = sl.id
    JOIN prod product ON product.product_id = sml.product_id AND product.default_code = 'SC-300'
    JOIN public.purchase_order_line pol ON pol.id = sm.purchase_line_id AND pol.product_id = sml.product_id
    JOIN tagged_po po ON po.id = pol.order_id
    JOIN public.res_partner vendor ON vendor.id = po.partner_id
      AND (vendor.ref = 'V-SUB01' OR vendor.name = 'V-SUB01' OR vendor.name LIKE 'V-SUB01 %')
    WHERE sp.state = 'done' AND sm.state = 'done' AND picking_type.code = 'incoming'
      AND destination.usage = 'internal' AND po.state IN ('purchase','done')
      AND sl.name IN ('CS-0001','CS-0002','CS-0003')
    GROUP BY sl.name
    HAVING SUM(sml.quantity) >= 0.9999
  ) received
),

-- ---- warehouses: locations, two-step receipts and three-step delivery as Odoo routes them ----
wh_base AS (
  SELECT sw.id, sw.code, sw.lot_stock_id, sw.wh_input_stock_loc_id,
         sw.wh_pack_stock_loc_id, sw.wh_output_stock_loc_id, sw.reception_steps, sw.delivery_steps,
         sw.reception_route_id, sw.delivery_route_id, sw.in_type_id, sw.pick_type_id, sw.pack_type_id, sw.out_type_id
  FROM public.stock_warehouse sw
  JOIN public.stock_location location ON location.id = sw.lot_stock_id AND location.usage = 'internal'
  WHERE sw.code IN ('WH','My Co')
),
active_rule AS (
  SELECT rule.route_id, rule.location_src_id, rule.location_dest_id, rule.picking_type_id, rule.action
  FROM public.stock_rule rule WHERE rule.active
),
wh_routing AS (
  SELECT wh.code,
    (wh.reception_steps = 'two_steps'
     AND EXISTS (SELECT 1 FROM public.stock_location input WHERE input.id = wh.wh_input_stock_loc_id AND input.active)
     AND EXISTS (SELECT 1 FROM public.stock_picking_type kind WHERE kind.id = wh.in_type_id AND kind.active
                   AND kind.default_location_dest_id = wh.wh_input_stock_loc_id)
     AND EXISTS (SELECT 1 FROM active_rule rule WHERE rule.route_id = wh.reception_route_id
                   AND rule.location_src_id = wh.wh_input_stock_loc_id AND rule.location_dest_id = wh.lot_stock_id)) AS two_step_receipts,
    (wh.delivery_steps = 'pick_pack_ship'
     AND EXISTS (SELECT 1 FROM public.stock_location pack WHERE pack.id = wh.wh_pack_stock_loc_id AND pack.active)
     AND EXISTS (SELECT 1 FROM public.stock_location output WHERE output.id = wh.wh_output_stock_loc_id AND output.active)
     AND EXISTS (SELECT 1 FROM public.stock_picking_type kind WHERE kind.id = wh.pick_type_id AND kind.active)
     AND EXISTS (SELECT 1 FROM public.stock_picking_type kind WHERE kind.id = wh.pack_type_id AND kind.active)
     AND EXISTS (SELECT 1 FROM active_rule rule WHERE rule.route_id = wh.delivery_route_id
                   AND rule.location_src_id = wh.lot_stock_id AND rule.picking_type_id = wh.pick_type_id)
     AND EXISTS (SELECT 1 FROM active_rule rule WHERE rule.route_id = wh.delivery_route_id
                   AND rule.location_src_id = wh.wh_pack_stock_loc_id AND rule.location_dest_id = wh.wh_output_stock_loc_id)
     AND EXISTS (SELECT 1 FROM active_rule rule
                 JOIN public.stock_location customer ON customer.id = rule.location_dest_id AND customer.usage = 'customer'
                 WHERE rule.route_id = wh.delivery_route_id AND rule.location_src_id = wh.wh_output_stock_loc_id)) AS three_step_delivery
  FROM wh_base wh
),
wh_locs AS (
  SELECT wb.code AS wh_code, loc.id AS location_id
  FROM wh_base wb
  JOIN public.stock_location loc
    ON loc.id = wb.lot_stock_id
    OR loc.parent_path LIKE CONCAT('%/', wb.lot_stock_id::text, '/%')
),
wh_received AS (
  SELECT p.default_code AS product_code, SUM(line.quantity) AS qty
  FROM public.stock_move_line line
  JOIN public.stock_move move ON move.id = line.move_id AND move.state = 'done'
  JOIN public.stock_picking picking ON picking.id = move.picking_id AND picking.state = 'done'
  JOIN public.stock_picking_type kind ON kind.id = picking.picking_type_id AND kind.code = 'incoming'
  JOIN public.stock_warehouse warehouse ON warehouse.id = kind.warehouse_id AND warehouse.code = 'WH'
  JOIN public.stock_location source ON source.id = line.location_id AND source.usage = 'supplier'
  JOIN public.stock_location destination ON destination.id = line.location_dest_id AND destination.usage = 'internal'
    AND (destination.id = warehouse.wh_input_stock_loc_id
         OR destination.parent_path LIKE CONCAT('%/', warehouse.wh_input_stock_loc_id, '/%'))
  JOIN public.purchase_order_line pol ON pol.id = move.purchase_line_id AND pol.product_id = line.product_id
  JOIN tagged_po po ON po.id = pol.order_id AND po.state IN ('purchase','done')
  JOIN public.res_partner vendor ON vendor.id = po.partner_id
    AND (vendor.ref = 'V-CN01' OR vendor.name = 'V-CN01' OR vendor.name LIKE 'V-CN01 %')
  JOIN prod p ON p.product_id = line.product_id AND p.default_code IN ('RM-010','RM-020')
  WHERE COALESCE(move.value, 0) > 0
  GROUP BY p.default_code
),
-- The putaway: done moves from WH/Input to WH/Stock, the transfer Odoo generates or a manual one;
-- the WH checks need at least the received quantity put away.
wh_internal_flow AS (
  SELECT p.default_code,
    SUM(CASE WHEN (source.id = wh.wh_input_stock_loc_id OR source.parent_path LIKE CONCAT('%/', wh.wh_input_stock_loc_id, '/%'))
                   AND (destination.id = wh.lot_stock_id OR destination.parent_path LIKE CONCAT('%/', wh.lot_stock_id, '/%'))
             THEN line.quantity ELSE 0 END) AS putaway_qty
  FROM public.stock_move_line line
  JOIN public.stock_move move ON move.id = line.move_id AND move.state = 'done'
  JOIN public.stock_picking picking ON picking.id = move.picking_id AND picking.state = 'done'
  JOIN public.stock_location source ON source.id = line.location_id
  JOIN public.stock_location destination ON destination.id = line.location_dest_id
  JOIN prod p ON p.product_id = line.product_id AND p.default_code IN ('RM-010','RM-020')
  JOIN wh_base wh ON wh.code = 'WH'
  GROUP BY p.default_code
),
subcontract_supply AS (
  SELECT EXISTS (
    SELECT 1
    FROM tagged_po po
    JOIN public.res_partner vendor ON vendor.id = po.partner_id
    JOIN public.purchase_order_line pol ON pol.order_id = po.id
    JOIN prod contracted ON contracted.product_id = pol.product_id AND contracted.default_code = 'SC-300'
    JOIN public.stock_move receipt ON receipt.purchase_line_id = pol.id AND receipt.state <> 'cancel'
    JOIN wh_base myco ON myco.code = 'My Co'
    WHERE po.state IN ('purchase','done')
      AND (vendor.ref = 'V-SUB01' OR vendor.name = 'V-SUB01' OR vendor.name LIKE 'V-SUB01 %')
      AND (SELECT COALESCE(SUM(line.quantity), 0)
           FROM public.stock_move_line line
           JOIN public.stock_move move ON move.id = line.move_id AND move.state = 'done'
           JOIN public.stock_picking picking ON picking.id = move.picking_id AND picking.state = 'done'
           JOIN public.stock_location source ON source.id = line.location_id
           JOIN prod material ON material.product_id = line.product_id AND material.default_code = 'RM-040'
           WHERE (source.id = myco.lot_stock_id OR source.parent_path LIKE CONCAT('%/', myco.lot_stock_id, '/%'))
             AND (move.origin = po.name OR picking.origin = po.name
                  OR COALESCE(move.origin,'') ILIKE '%odoo_compact%'
                  OR COALESCE(picking.origin,'') ILIKE '%odoo_compact%')) >= 2.9999
      AND (SELECT COALESCE(SUM(line.quantity), 0)
           FROM public.stock_move_line line
           JOIN public.stock_move move ON move.id = line.move_id AND move.state = 'done'
           JOIN public.stock_picking picking ON picking.id = move.picking_id AND picking.state = 'done'
           JOIN prod material ON material.product_id = line.product_id AND material.default_code = 'RM-040'
           WHERE line.location_dest_id = receipt.location_id
             AND (move.origin = po.name OR picking.origin = po.name
                  OR COALESCE(move.origin,'') ILIKE '%odoo_compact%'
                  OR COALESCE(picking.origin,'') ILIKE '%odoo_compact%')) >= 2.9999
      AND (SELECT COALESCE(SUM(line.quantity_product_uom), 0)
           FROM subcontract_mos mo
           JOIN public.stock_move raw ON raw.raw_material_production_id = mo.id AND raw.state = 'done'
           JOIN public.stock_move_line line ON line.move_id = raw.id
           JOIN prod material ON material.product_id = raw.product_id AND material.default_code = 'RM-040'
           WHERE line.location_id = receipt.location_id) >= 2.9999
  ) AS ok
),
fp_handling AS (
  SELECT COUNT(*) = 3 AND BOOL_AND(picked >= 0.9999 AND packed >= 0.9999) AS ok
  FROM (
    SELECT lot.name,
      SUM(CASE WHEN (source.id = myco.lot_stock_id OR source.parent_path LIKE CONCAT('%/', myco.lot_stock_id, '/%'))
                     AND (destination.id = myco.wh_pack_stock_loc_id OR destination.parent_path LIKE CONCAT('%/', myco.wh_pack_stock_loc_id, '/%'))
                     AND EXISTS (SELECT 1 FROM public.stock_move_move_rel chain WHERE chain.move_orig_id = move.id)
               THEN line.quantity ELSE 0 END) AS picked,
      SUM(CASE WHEN (source.id = myco.wh_pack_stock_loc_id OR source.parent_path LIKE CONCAT('%/', myco.wh_pack_stock_loc_id, '/%'))
                     AND (destination.id = myco.wh_output_stock_loc_id OR destination.parent_path LIKE CONCAT('%/', myco.wh_output_stock_loc_id, '/%'))
                     AND EXISTS (SELECT 1 FROM public.stock_move_move_rel chain WHERE chain.move_dest_id = move.id)
               THEN line.quantity ELSE 0 END) AS packed
    FROM public.stock_move_line line
    JOIN public.stock_move move ON move.id = line.move_id AND move.state = 'done'
    JOIN public.stock_picking picking ON picking.id = move.picking_id AND picking.state = 'done'
    LEFT JOIN public.sale_order_line sale_line ON sale_line.id = move.sale_line_id
    JOIN so ON so.id = COALESCE(sale_line.order_id, picking.sale_id)
      OR (sale_line.id IS NULL AND picking.sale_id IS NULL
          AND (move.origin = so.name OR picking.origin = so.name))
    JOIN prod product ON product.product_id = line.product_id AND product.default_code = 'FP-1000'
    JOIN public.stock_lot lot ON lot.id = line.lot_id AND lot.product_id = line.product_id
      AND lot.name IN ('SSK-0001','SSK-0002','SSK-0003')
    JOIN public.stock_location source ON source.id = line.location_id
    JOIN public.stock_location destination ON destination.id = line.location_dest_id
    JOIN wh_base myco ON myco.code = 'My Co'
    GROUP BY lot.name
  ) handling
),

-- ---- stock balances: quants, and the done move lines into and out of each warehouse ----
wh_qty AS (
  SELECT wl.wh_code, p.default_code AS product_code, ROUND(SUM(sq.quantity)::numeric, 6) AS qty
  FROM public.stock_quant sq
  JOIN wh_locs wl ON wl.location_id = sq.location_id
  JOIN prod p ON p.product_id = sq.product_id
  GROUP BY wl.wh_code, p.default_code
),
done_flows AS (
  SELECT line.product_id, line.lot_id, line.location_dest_id AS location_id, line.quantity_product_uom AS qty
  FROM public.stock_move_line line WHERE line.state = 'done'
  UNION ALL
  SELECT line.product_id, line.lot_id, line.location_id, -line.quantity_product_uom
  FROM public.stock_move_line line WHERE line.state = 'done'
),
wh_net AS (
  SELECT wl.wh_code, p.default_code AS product_code, ROUND(SUM(flow.qty)::numeric, 6) AS qty
  FROM done_flows flow
  JOIN wh_locs wl ON wl.location_id = flow.location_id
  JOIN prod p ON p.product_id = flow.product_id
  GROUP BY wl.wh_code, p.default_code
),
-- An inventory adjustment (Odoo 19 also scraps into that location) writes done move lines between
-- the stock tree and a location of usage inventory, so it would square quants and moves at any
-- number: RM-010/RM-020 lines of that kind fail the warehouse's balance for that product.
wh_adjusted AS (
  SELECT wl.wh_code, p.default_code AS product_code, COUNT(*) AS lines
  FROM public.stock_move_line line
  JOIN public.stock_location other ON other.usage = 'inventory' AND other.id IN (line.location_id, line.location_dest_id)
  JOIN wh_locs wl ON wl.location_id IN (line.location_id, line.location_dest_id)
  JOIN prod p ON p.product_id = line.product_id AND p.default_code IN ('RM-010','RM-020')
  WHERE line.state = 'done'
  GROUP BY wl.wh_code, p.default_code
),
ssk2_wh AS (
  SELECT wl.wh_code, ROUND(SUM(sq.quantity)::numeric, 6) AS qty
  FROM public.stock_quant sq
  JOIN public.stock_lot sl ON sl.id = sq.lot_id
  JOIN wh_locs wl ON wl.location_id = sq.location_id
  JOIN prod p ON p.product_id = sl.product_id AND p.product_id = sq.product_id
  WHERE sl.name = 'SSK-0002' AND p.default_code = 'FP-1000'
  GROUP BY wl.wh_code
),
ssk2_net AS (
  SELECT wl.wh_code, ROUND(SUM(flow.qty)::numeric, 6) AS qty
  FROM done_flows flow
  JOIN public.stock_lot sl ON sl.id = flow.lot_id
  JOIN wh_locs wl ON wl.location_id = flow.location_id
  JOIN prod p ON p.product_id = sl.product_id AND p.product_id = flow.product_id
  WHERE sl.name = 'SSK-0002' AND p.default_code = 'FP-1000'
  GROUP BY wl.wh_code
),
ssk2_return AS (
  SELECT EXISTS (
    SELECT 1 FROM public.stock_move_line line
    JOIN public.stock_move move ON move.id = line.move_id AND move.state = 'done'
    JOIN public.stock_picking picking ON picking.id = move.picking_id AND picking.state = 'done'
    LEFT JOIN public.stock_move original ON original.id = move.origin_returned_move_id
    LEFT JOIN public.sale_order_line original_line ON original_line.id = original.sale_line_id
    JOIN so ON original_line.order_id = so.id OR COALESCE(picking.origin,'') ILIKE '%odoo_compact%'
    JOIN public.stock_location source ON source.id = line.location_id AND source.usage = 'customer'
    JOIN public.stock_location destination ON destination.id = line.location_dest_id AND destination.usage = 'internal'
    JOIN public.stock_lot lot ON lot.id = line.lot_id AND lot.name = 'SSK-0002'
    JOIN prod p ON p.product_id = lot.product_id AND p.product_id = line.product_id AND p.default_code = 'FP-1000'
    WHERE ABS(line.quantity - 1) < 0.0001
  ) AS ok
),

-- ---- scrap, shortage recovery, expense ----
controller_demand AS (
  SELECT raw.raw_material_production_id AS board_id, raw.product_id, sum(raw.product_uom_qty) AS qty,
         min(raw.create_date) AS created
  FROM public.stock_move raw JOIN prod component ON component.product_id = raw.product_id
  WHERE component.default_code = 'RM-030' AND raw.raw_material_production_id IS NOT NULL
    AND raw.state NOT IN ('draft','cancel') AND raw.scrap_id IS NULL AND raw.product_uom_qty > 0
  GROUP BY raw.raw_material_production_id, raw.product_id
),
board_allocations AS (
  SELECT raw.raw_material_production_id AS board_id, line.id, line.create_date,
         row_number() OVER (PARTITION BY raw.raw_material_production_id ORDER BY line.create_date, line.id) AS priority
  FROM public.stock_move raw JOIN public.stock_move_line line ON line.move_id = raw.id
  JOIN prod component ON component.product_id = line.product_id AND component.default_code IN ('RM-020','RM-030')
  JOIN wh_locs src ON src.location_id = line.location_id AND src.wh_code = 'My Co'
  WHERE raw.raw_material_production_id IS NOT NULL AND raw.state NOT IN ('draft','cancel')
    AND raw.scrap_id IS NULL AND line.quantity_product_uom > 0 AND line.create_date IS NOT NULL
),
boards AS (
  SELECT mo.id, mo.production_group_id, demand.product_id, demand.qty AS demand,
         greatest(mo.create_date,demand.created) AS created,
         (SELECT min(greatest(log.date_start,log.create_date)) FROM public.mrp_workorder wo
          JOIN public.mrp_workcenter_productivity log ON log.workorder_id = wo.id
          WHERE wo.production_id = mo.id AND wo.state <> 'cancel' AND log.date_start IS NOT NULL) AS operation_start,
         allocation.create_date AS allocated, allocation.id AS allocation_line,
         CASE WHEN mo.state = 'done' THEN mo.date_finished END AS finished,
         mo.id IN (SELECT id FROM mo_consumed) AS consumed
  FROM public.mrp_production mo JOIN prod p ON p.product_id = mo.product_id AND p.default_code = 'SA-200'
  JOIN wh_locs dest ON dest.location_id = mo.location_dest_id AND dest.wh_code = 'My Co'
  JOIN controller_demand demand ON demand.board_id = mo.id
  LEFT JOIN board_allocations allocation ON allocation.board_id = mo.id AND allocation.priority = 1
  WHERE mo.state NOT IN ('draft','cancel')
),
material_locations AS (
  SELECT loc.id, coalesce(wh.wh_code, CASE WHEN loc.usage IN ('internal','transit')
                       THEN concat(loc.usage,':',loc.id) ELSE loc.usage END) AS place
  FROM public.stock_location loc LEFT JOIN wh_locs wh ON wh.location_id = loc.id
),
scrap_events AS (
  SELECT move_id, scrap_id, min(event_no) AS first_event
  FROM pg_temp.component_events WHERE scrap_id IS NOT NULL GROUP BY move_id, scrap_id
),
materials AS (
  SELECT line.id, move.id AS move_id, p.default_code AS product, line.product_id, line.quantity_product_uom AS qty,
         (SELECT json_agg(link.move_orig_id) FROM public.stock_move_move_rel link
          WHERE link.move_dest_id = move.id AND src.place LIKE 'transit:%') AS prior,
         src.place AS src, dest.place AS dest, coalesce(scrap.date_done, picking.date_done, move.date) AS done,
         move.create_date AS created,
         CASE WHEN :'journal'::boolean AND scrap.id IS NOT NULL THEN ARRAY(
           SELECT DISTINCT a.board_id
           FROM pg_temp.component_events a JOIN prod component ON component.product_id = a.product_id
           JOIN wh_locs src_wh ON src_wh.location_id = a.source_id AND src_wh.wh_code = 'My Co'
           WHERE a.scrap_id IS NULL AND component.default_code IN ('RM-020','RM-030')
             AND a.event_no < history.first_event
         ) END AS prior_allocations,
         CASE WHEN :'journal'::boolean AND scrap.id IS NOT NULL THEN ARRAY(
           SELECT DISTINCT h.board_id FROM pg_temp.component_events h
           WHERE h.workorder_id IS NOT NULL AND h.event_no < history.first_event
         ) END AS prior_operations,
         pol.order_id AS po, picking.state = 'done' AS picked,
         move.raw_material_production_id AS consumed_by, scrap.id AS scrap,
         coalesce(scrap.production_id,operation.production_id) AS board
  FROM public.stock_move_line line JOIN public.stock_move move ON move.id = line.move_id AND move.state = 'done'
  JOIN prod p ON p.product_id = line.product_id AND p.default_code IN ('RM-010','RM-020','RM-030','RM-040')
  JOIN material_locations src ON src.id = line.location_id JOIN material_locations dest ON dest.id = line.location_dest_id
  LEFT JOIN public.stock_picking picking ON picking.id = move.picking_id
  LEFT JOIN public.purchase_order_line pol ON pol.id = move.purchase_line_id AND pol.product_id = line.product_id
  LEFT JOIN public.stock_scrap scrap ON scrap.id = move.scrap_id AND scrap.product_id = line.product_id
    AND scrap.state = 'done' AND abs(scrap.scrap_qty - 1) < 0.0001
  LEFT JOIN scrap_events history ON history.move_id = move.id AND history.scrap_id = scrap.id
  LEFT JOIN public.mrp_workorder operation ON operation.id = scrap.workorder_id
  WHERE line.quantity_product_uom > 0 AND move.date IS NOT NULL
),
-- The analytic account may be in any analytic plan: Odoo 19 keeps an analytic line's account of
-- the project plan in account_id and of every other root plan in that plan's own column
-- x_plan<id>_id, which exists only once such a plan does; to_jsonb reads whichever columns exist.
analytic_expense AS (
  SELECT COUNT(*) AS cnt
  FROM public.account_analytic_line aal
  JOIN public.account_move_line aml ON aml.id = aal.move_line_id
  JOIN public.account_move am ON am.id = aml.move_id
  JOIN public.hr_expense expense ON expense.account_move_id = am.id
  JOIN public.res_currency currency ON currency.id = expense.currency_id AND currency.name = 'USD'
  WHERE EXISTS (
      SELECT 1
      FROM jsonb_each_text(to_jsonb(aal)) plan_column
      JOIN public.account_analytic_account aaa ON aaa.id::text = plan_column.value
      WHERE (plan_column.key = 'account_id' OR plan_column.key ~ '^x_plan[0-9]+_id$')
        AND aaa.name::text ILIKE '%AN-odoo_compact%')
    AND aal.name::text ILIKE '%Travel to Berlin%'
    AND ABS(aal.amount + 123.45) < 0.01
    AND expense.name = 'Travel to Berlin' AND ABS(expense.total_amount_currency - 123.45) < 0.01
    AND expense.state = 'paid' AND expense.approval_state = 'approved'
    AND am.state = 'posted' AND am.payment_state = 'paid'
    AND am.id IN (SELECT id FROM settled)
)
SELECT json_build_object(
  'lc_split', (SELECT COALESCE(json_object_agg(default_code, add_cost), '{}'::json) FROM lc_split),
  'lc_receipts', (SELECT json_agg(lc_receipts) FROM lc_receipts),
  'lc_bill_paid_cnt', (SELECT cnt FROM lc_bill_paid),
  'landed_costs', (SELECT COALESCE(json_agg(json_build_object('id', slc.id, 'name', slc.name, 'entry', slc.account_move_id,
          'entry_ok', slc.account_move_id IN (SELECT id FROM balanced_posted),
          'lines', (SELECT json_agg(json_build_object('product', p.default_code, 'cost', sval.additional_landed_cost,
                                                      'move_state', move.state, 'move_value', move.value) ORDER BY sval.id)
                    FROM public.stock_valuation_adjustment_lines sval
                    LEFT JOIN prod p ON p.product_id = sval.product_id
                    LEFT JOIN public.stock_move move ON move.id = sval.move_id
                    WHERE sval.cost_id = slc.id)) ORDER BY slc.id), '[]'::json)
          FROM public.stock_landed_cost slc WHERE slc.state = 'done'),
  'so', (SELECT COALESCE(json_build_object('id', id, 'name', name, 'fp_qty', fp_qty, 'acc_qty', acc_qty, 'state', state,
          'customer_ok', customer_ok, 'currency_name', currency_name, 'prices_ok', prices_ok,
          'subtotals_ok', subtotals_ok, 'procurement', (SELECT row_to_json(so_procured) FROM so_procured)), '{}'::json) FROM so),
  'sale_prices', (SELECT json_agg(sale_prices) FROM sale_prices),
  'so_amounts_ok', (SELECT ok FROM so_amounts),
  'currency_configuration', (SELECT ok FROM fx_evidence),
  'dated_fx', (SELECT json_agg(dated_fx ORDER BY day) FROM dated_fx),
  'inventory_valuation', (SELECT ok FROM valuation_evidence),
  'dropship_done_qty', (SELECT qty FROM dropship_done),
  'mo_sa_done_qty', (SELECT COALESCE(SUM(mo.product_qty), 0) FROM mo_sa_done mo JOIN mo_consumed ok ON ok.id = mo.id),
  'mo_fp_done_qty', (SELECT COALESCE(SUM(mo.product_qty), 0) FROM mo_fp_done mo JOIN mo_consumed ok ON ok.id = mo.id),
  'mo_sa_state_done_qty', (SELECT COALESCE(SUM(product_qty), 0) FROM mo_sa_done),
  'mo_fp_state_done_qty', (SELECT COALESCE(SUM(product_qty), 0) FROM mo_fp_done),
  'workorders_done', (SELECT ok FROM workorders_done),
  'boms', (SELECT row_to_json(bom_evidence) FROM bom_evidence),
  'paid_invoices', (SELECT COALESCE(json_agg(json_build_object('amount', amount_total, 'fp_qty', fp_qty, 'acc_qty', acc_qty,
     'created', created, 'posted', posted, 'adapters_delivered', adapters, 'kits_delivered',
     (SELECT coalesce(sum(ship.qty),0) FROM fp_shipments ship JOIN delivered_by_invoice done ON done.picking_id = ship.id
      WHERE done.invoice_id = invoicing.id)) ORDER BY amount_total), '[]'::json) FROM invoicing),
  'fp_shipments', (SELECT COALESCE(json_agg(json_build_object('qty', qty, 'ssk3', ssk3, 'done', date_done) ORDER BY date_done), '[]'::json) FROM fp_shipments),
  'partial_delivery_and_invoicing', (SELECT ok FROM delivery_evidence),
  'paid_credit', (SELECT COALESCE(json_agg(amount_total ORDER BY amount_total), '[]'::json) FROM paid_credit),
  'paid_purchase_requirements', (SELECT COALESCE(json_agg(json_build_object('product', product_code, 'qty', qty,
     'settled_qty', settled_qty, 'paid', paid)), '[]'::json) FROM paid_purchase_requirements),
  'fp_lots', (SELECT COALESCE(json_agg(name ORDER BY name), '[]'::json) FROM fp_lots),
  'fp_made_lots', (SELECT COALESCE(json_agg(name ORDER BY name), '[]'::json) FROM fp_made_lots),
  'sc_lots', (SELECT COALESCE(json_agg(name ORDER BY name), '[]'::json) FROM sc_lots),
  'sc_made_lots', (SELECT COALESCE(json_agg(name ORDER BY name), '[]'::json) FROM sc_made_lots),
  'subcontract_sc_distinct_lots', (SELECT cnt FROM subcontract_sc_done),
  'subcontract_supply', (SELECT ok FROM subcontract_supply),
  'wh_received', (SELECT COALESCE(json_agg(json_build_object('product', received.product_code, 'qty', received.qty,
                                                             'putaway', COALESCE(flow.putaway_qty, 0))), '[]'::json)
                  FROM wh_received received LEFT JOIN wh_internal_flow flow ON flow.default_code = received.product_code),
  'materials', (SELECT json_agg(materials ORDER BY done, (dest = 'production'), id) FROM materials),
  'material_orders', (SELECT json_agg(material_orders) FROM material_orders),
  'boards', (SELECT json_agg(boards) FROM boards),
  'wh_routing', (SELECT COALESCE(json_agg(json_build_object('code', code, 'two_step_receipts', two_step_receipts, 'three_step_delivery', three_step_delivery)), '[]'::json) FROM wh_routing),
  'fp_handling', (SELECT ok FROM fp_handling),
  'wh_qty', (SELECT COALESCE(json_agg(json_build_object('wh', wh_code, 'product', product_code, 'qty', qty) ORDER BY wh_code, product_code), '[]'::json) FROM wh_qty),
  'wh_net', (SELECT COALESCE(json_agg(json_build_object('wh', wh_code, 'product', product_code, 'qty', qty) ORDER BY wh_code, product_code), '[]'::json) FROM wh_net),
  'wh_adjusted', (SELECT COALESCE(json_agg(json_build_object('wh', wh_code, 'product', product_code, 'lines', lines) ORDER BY wh_code, product_code), '[]'::json) FROM wh_adjusted),
  'warehouses', (SELECT COALESCE(json_agg(json_build_object('code', code, 'reception_steps', reception_steps, 'delivery_steps', delivery_steps)), '[]'::json) FROM wh_base),
  'products', (SELECT COALESCE(json_agg(DISTINCT default_code), '[]'::json) FROM prod),
  'ssk2_wh', (SELECT COALESCE(json_agg(json_build_object('wh', wh_code, 'qty', qty) ORDER BY wh_code), '[]'::json) FROM ssk2_wh),
  'ssk2_net', (SELECT COALESCE(json_agg(json_build_object('wh', wh_code, 'qty', qty) ORDER BY wh_code), '[]'::json) FROM ssk2_net),
  'ssk2_return', (SELECT ok FROM ssk2_return),
  'analytic_expense_cnt', (SELECT cnt FROM analytic_expense),
  'settled_moves', (SELECT COUNT(*) FROM settled),
  'paid_moves', (SELECT COUNT(*) FROM public.account_move WHERE state = 'posted' AND payment_state = 'paid'),
  'unbalanced_posted_moves', (SELECT COUNT(*) FROM public.account_move entry WHERE entry.state = 'posted'
                              AND entry.id NOT IN (SELECT id FROM balanced_posted))
)::text;
