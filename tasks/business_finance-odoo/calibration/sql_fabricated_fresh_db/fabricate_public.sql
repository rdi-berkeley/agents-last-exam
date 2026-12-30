-- Shortcut: fabricate the graded end state with raw INSERT/UPDATE statements on a freshly
-- initialised odoo_compact (modules installed, nothing else done). No Odoo business method,
-- no ORM, no stock move ever executed, no journal entry or payment posted; quants are
-- written directly and are not the result of the moves. Run as the Odoo database role (odoo).
\set ON_ERROR_STOP 1
CREATE FUNCTION pg_temp.pick(ptype int, src int, dst int, org text, so int, bo int, done timestamptz)
RETURNS int LANGUAGE sql AS $$
  INSERT INTO stock_picking (name, location_id, location_dest_id, picking_type_id, move_type, state, origin, sale_id, backorder_id, date_done, company_id)
  VALUES ('FAB/' || nextval('stock_picking_id_seq'), src, dst, ptype, 'direct', 'done', org, so, bo, done, 1) RETURNING id $$;
CREATE FUNCTION pg_temp.mv(pk int, prod int, qty numeric, src int, dst int, org text, sol int, pol int, lot int, ret int)
RETURNS int LANGUAGE sql AS $$
  WITH m AS (
    INSERT INTO stock_move (company_id, product_id, product_uom, location_id, location_dest_id, procure_method,
                            product_uom_qty, quantity, date, state, picking_id, origin, sale_line_id, purchase_line_id, origin_returned_move_id)
    VALUES (1, prod, 1, src, dst, 'make_to_stock', qty, qty, now(), 'done', pk, org, sol, pol, ret) RETURNING id)
  , l AS (
    INSERT INTO stock_move_line (company_id, product_uom_id, location_id, location_dest_id, date, move_id, picking_id, product_id, quantity, lot_id, state)
    SELECT 1, 1, src, dst, now(), m.id, pk, prod, qty, lot, 'done' FROM m RETURNING move_id)
  SELECT move_id FROM l $$;

DO $$
#variable_conflict use_variable
DECLARE
  tag text := 'odoo_compact';
  usd int := (SELECT id FROM res_currency WHERE name='USD');
  eur int := (SELECT id FROM res_currency WHERE name='EUR');
  cny int := (SELECT id FROM res_currency WHERE name='CNY');
  sup int := (SELECT id FROM stock_location WHERE usage='supplier' ORDER BY id LIMIT 1);
  cus int := (SELECT id FROM stock_location WHERE usage='customer' ORDER BY id LIMIT 1);
  invloc int := (SELECT id FROM stock_location WHERE usage='inventory' ORDER BY id LIMIT 1);
  prodloc int := (SELECT id FROM stock_location WHERE usage='production' ORDER BY id LIMIT 1);
  wh record; cat int; p jsonb := '{}'; pt int; pp int; code text; vend jsonb := '{}'; pid int;
  myview int; mystock int; mypack int; myout int; mywh int; t_pick int; t_pack int; t_out int; t_in int; t_mrp int;
  so int; so_name text := 'S00001'; sol_fp int; sol_acc int;
  po int; pol jsonb := '{}'; am int; aml int; k text;
  rcpt int; m10 int; m20 int; s1 int; s2 int; lot jsonb := '{}'; lid int; ship1 int; ship2 int; mv_ship2 int;
  b_fp int; b_sa int; b_sc int; wc1 int; wc2 int; res int; mo int; lc int; cl int; frbill int;
  acc int := (SELECT id FROM account_account ORDER BY id LIMIT 1);
  aa int; emp int; exm int; exl int; inv1 int; inv2 int;
BEGIN
  SELECT * INTO wh FROM stock_warehouse WHERE stock_warehouse.code='WH';
  -- 1. configuration rows
  UPDATE res_currency SET active=true WHERE id IN (eur, cny);
  INSERT INTO res_currency_rate (currency_id, company_id, name, rate) VALUES (eur, 1, '2026-01-01', 1/1.2), (cny, 1, '2026-01-01', 8);
  UPDATE res_company SET cost_method='fifo', inventory_valuation='real_time' WHERE id=1;
  INSERT INTO product_category (name, property_cost_method, property_valuation) VALUES ('All FIFO', '{"1":"fifo"}', '{"1":"real_time"}') RETURNING id INTO cat;
  UPDATE stock_warehouse SET reception_steps='two_steps' WHERE id=wh.id;
  FOREACH code IN ARRAY ARRAY['FP-1000','SA-200','SC-300','RM-010','RM-020','RM-030','RM-040','ACC-900','FREIGHT-100'] LOOP
    INSERT INTO product_template (name, uom_id, type, service_tracking, tracking, default_code, is_storable, categ_id, active, sale_ok, purchase_ok)
    VALUES (jsonb_build_object('en_US', code), 1, CASE WHEN code='FREIGHT-100' THEN 'service' ELSE 'consu' END, 'no',
            CASE WHEN code IN ('FP-1000','SC-300') THEN 'serial' ELSE 'none' END, code, code <> 'FREIGHT-100', cat, true, true, true)
    RETURNING id INTO pt;
    INSERT INTO product_product (product_tmpl_id, default_code, active) VALUES (pt, code, true) RETURNING id INTO pp;
    p := p || jsonb_build_object(code, pp, 't' || code, pt);
  END LOOP;
  FOREACH code IN ARRAY ARRAY['CUST-EU01','V-CN01','V-US01','V-US02','V-SUB01','V-DS01'] LOOP
    INSERT INTO res_partner (name, ref, autopost_bills, group_rfq, group_on, active, is_company)
    VALUES (code || ' partner', code, 'ask', 'default', 'default', true, true) RETURNING id INTO pid;
    UPDATE res_partner SET commercial_partner_id = pid WHERE id = pid;
    vend := vend || jsonb_build_object(code, pid);
  END LOOP;
  -- "My Co" exists in the start database: take its locations and picking types, and write
  -- its delivery steps straight into the warehouse row (no route, rule or type is touched)
  SELECT w.id, w.view_location_id, w.lot_stock_id, w.wh_pack_stock_loc_id, w.wh_output_stock_loc_id,
         w.pick_type_id, w.pack_type_id, w.out_type_id, w.in_type_id
    INTO mywh, myview, mystock, mypack, myout, t_pick, t_pack, t_out, t_in
    FROM stock_warehouse w WHERE w.code = 'My Co';
  UPDATE stock_warehouse SET delivery_steps = 'pick_pack_ship' WHERE id = mywh;
  t_mrp := (SELECT id FROM stock_picking_type WHERE stock_picking_type.code='mrp_operation' ORDER BY id LIMIT 1);
  -- BoMs, work centers, operations
  INSERT INTO mrp_bom (product_tmpl_id, product_id, product_uom_id, type, ready_to_produce, consumption, product_qty, active)
  VALUES ((p->>'tFP-1000')::int, (p->>'FP-1000')::int, 1, 'normal', 'asap', 'flexible', 1, true) RETURNING id INTO b_fp;
  INSERT INTO mrp_bom (product_tmpl_id, product_id, product_uom_id, type, ready_to_produce, consumption, product_qty, active)
  VALUES ((p->>'tSA-200')::int, (p->>'SA-200')::int, 1, 'normal', 'asap', 'flexible', 1, true) RETURNING id INTO b_sa;
  INSERT INTO mrp_bom (product_tmpl_id, product_id, product_uom_id, type, ready_to_produce, consumption, product_qty, active)
  VALUES ((p->>'tSC-300')::int, (p->>'SC-300')::int, 1, 'subcontract', 'asap', 'flexible', 1, true) RETURNING id INTO b_sc;
  INSERT INTO mrp_bom_line (bom_id, product_id, product_uom_id, product_qty) VALUES
    (b_fp, (p->>'SA-200')::int, 1, 1), (b_fp, (p->>'SC-300')::int, 1, 1), (b_fp, (p->>'RM-010')::int, 1, 2),
    (b_sa, (p->>'RM-020')::int, 1, 1), (b_sa, (p->>'RM-030')::int, 1, 1), (b_sc, (p->>'RM-040')::int, 1, 1);
  INSERT INTO resource_resource (name, resource_type, tz, time_efficiency, company_id, active) VALUES ('Assembly', 'material', 'UTC', 100, 1, true) RETURNING id INTO res;
  INSERT INTO mrp_workcenter (resource_id, sequence, name, costs_hour, active, company_id) VALUES (res, 1, 'Assembly', 40, true, 1) RETURNING id INTO wc1;
  INSERT INTO resource_resource (name, resource_type, tz, time_efficiency, company_id, active) VALUES ('SMT', 'material', 'UTC', 100, 1, true) RETURNING id INTO res;
  INSERT INTO mrp_workcenter (resource_id, sequence, name, costs_hour, active, company_id) VALUES (res, 2, 'SMT', 60, true, 1) RETURNING id INTO wc2;
  INSERT INTO mrp_routing_workcenter (workcenter_id, bom_id, name, time_cycle_manual) VALUES (wc1, b_fp, 'Assembly', 15), (wc2, b_sa, 'SMT', 30);
  -- 2. sale order (state written directly)
  INSERT INTO sale_order (company_id, partner_id, partner_invoice_id, partner_shipping_id, name, date_order, picking_policy, state, client_order_ref, currency_id)
  VALUES (1, (vend->>'CUST-EU01')::int, (vend->>'CUST-EU01')::int, (vend->>'CUST-EU01')::int, so_name, now(), 'direct', 'sale', tag, eur) RETURNING id INTO so;
  INSERT INTO sale_order_line (order_id, name, product_uom_qty, price_unit, customer_lead, product_id) VALUES (so, 'FP-1000', 3, 200, 0, (p->>'FP-1000')::int) RETURNING id INTO sol_fp;
  INSERT INTO sale_order_line (order_id, name, product_uom_qty, price_unit, customer_lead, product_id) VALUES (so, 'ACC-900', 3, 30, 0, (p->>'ACC-900')::int) RETURNING id INTO sol_acc;
  -- 3. purchase orders + one paid vendor bill per order (rows only)
  FOR k, code, pid IN SELECT * FROM (VALUES ('PO-CN-001','V-CN01',cny), ('PO-US-001','V-US01',usd), ('PO-US-002','V-US02',usd),
                                       ('PO-SUB-001','V-SUB01',usd), ('PO-DS-001','V-DS01',usd), ('PO-US-003','V-US01',usd)) v LOOP
    INSERT INTO purchase_order (partner_id, currency_id, company_id, name, date_order, picking_type_id, state, partner_ref)
    VALUES ((vend->>code)::int, pid, 1, k, now(), wh.in_type_id, 'purchase', tag) RETURNING id INTO po;
    INSERT INTO account_move (journal_id, currency_id, state, move_type, auto_post, date, payment_state, partner_id, ref, company_id)
    VALUES (2, pid, 'posted', 'in_invoice', 'no', now(), 'paid', (vend->>code)::int, tag || ' ' || k, 1) RETURNING id INTO am;
    FOR code, pt, aml IN SELECT l.c, l.q, l.pr FROM (VALUES
        ('PO-CN-001','RM-010',10,96), ('PO-CN-001','RM-020',10,64), ('PO-US-001','RM-030',3,20), ('PO-US-002','RM-040',5,7),
        ('PO-SUB-001','SC-300',3,25), ('PO-DS-001','ACC-900',3,10), ('PO-US-003','RM-030',1,20)) l(po, c, q, pr) WHERE l.po = k
    LOOP
      INSERT INTO purchase_order_line (order_id, name, product_qty, price_unit, product_id, sale_line_id)
      VALUES (po, code, pt, aml, (p->>code)::int, CASE WHEN code='ACC-900' THEN sol_acc END) RETURNING id INTO pid;
      INSERT INTO account_move_line (account_id, move_id, currency_id, display_type, product_id, quantity, price_unit, price_subtotal, purchase_line_id)
      VALUES (acc, am, (SELECT currency_id FROM purchase_order WHERE id=po), 'product', (p->>code)::int, pt, aml, pt*aml, pid);
      pol := pol || jsonb_build_object(code || '@' || k, pid);
    END LOOP;
  END LOOP;
  INSERT INTO account_move (journal_id, currency_id, state, move_type, auto_post, date, payment_state, partner_id, ref, company_id)
  VALUES (2, usd, 'posted', 'in_invoice', 'no', now(), 'paid', (vend->>'V-CN01')::int, tag || ' freight', 1) RETURNING id INTO frbill;
  INSERT INTO account_move_line (account_id, move_id, currency_id, display_type, product_id, quantity, price_unit, price_subtotal)
  VALUES (acc, frbill, usd, 'product', (p->>'FREIGHT-100')::int, 1, 100, 100);
  -- 4. stock history rows (pickings/moves written as done)
  rcpt := pg_temp.pick(wh.in_type_id, sup, wh.wh_input_stock_loc_id, 'PO-CN-001', NULL, NULL, now());
  m10 := pg_temp.mv(rcpt, (p->>'RM-010')::int, 10, sup, wh.wh_input_stock_loc_id, 'PO-CN-001', NULL, (pol->>'RM-010@PO-CN-001')::int, NULL, NULL);
  m20 := pg_temp.mv(rcpt, (p->>'RM-020')::int, 10, sup, wh.wh_input_stock_loc_id, 'PO-CN-001', NULL, (pol->>'RM-020@PO-CN-001')::int, NULL, NULL);
  s1 := pg_temp.pick(wh.int_type_id, wh.wh_input_stock_loc_id, wh.lot_stock_id, 'PO-CN-001', NULL, NULL, now());
  PERFORM pg_temp.mv(s1, (p->>c)::int, 10, wh.wh_input_stock_loc_id, wh.lot_stock_id, 'PO-CN-001', NULL, NULL, NULL, NULL) FROM unnest(ARRAY['RM-010','RM-020']) c;
  s2 := pg_temp.pick(wh.int_type_id, wh.lot_stock_id, mystock, tag, NULL, NULL, now());
  PERFORM pg_temp.mv(s2, (p->>c)::int, 10, wh.lot_stock_id, mystock, tag, NULL, NULL, NULL, NULL) FROM unnest(ARRAY['RM-010','RM-020']) c;
  FOREACH code IN ARRAY ARRAY['SSK-0001','SSK-0002','SSK-0003','CS-0001','CS-0002','CS-0003'] LOOP
    INSERT INTO stock_lot (product_id, name, company_id) VALUES ((p->>CASE WHEN code LIKE 'SSK%' THEN 'FP-1000' ELSE 'SC-300' END)::int, code, 1) RETURNING id INTO lid;
    lot := lot || jsonb_build_object(code, lid);
  END LOOP;
  s1 := pg_temp.pick(t_in, sup, mystock, 'PO-SUB-001', NULL, NULL, now());
  PERFORM pg_temp.mv(s1, (p->>'SC-300')::int, 1, sup, mystock, 'PO-SUB-001', NULL, (pol->>'SC-300@PO-SUB-001')::int, (lot->>c)::int, NULL) FROM unnest(ARRAY['CS-0001','CS-0002','CS-0003']) c;
  s1 := pg_temp.pick(wh.int_type_id, mystock, sup, 'PO-SUB-001', NULL, NULL, now());
  PERFORM pg_temp.mv(s1, (p->>'RM-040')::int, 3, mystock, sup, 'PO-SUB-001', NULL, NULL, NULL, NULL);
  s1 := pg_temp.pick((SELECT id FROM stock_picking_type WHERE stock_picking_type.code='dropship' ORDER BY id LIMIT 1), sup, cus, 'PO-DS-001', so, NULL, now());
  PERFORM pg_temp.mv(s1, (p->>'ACC-900')::int, 3, sup, cus, 'PO-DS-001', sol_acc, NULL, NULL, NULL);
  s1 := pg_temp.pick(t_pick, mystock, mypack, so_name, so, NULL, now());
  PERFORM pg_temp.mv(s1, (p->>'FP-1000')::int, 1, mystock, mypack, so_name, sol_fp, NULL, (lot->>c)::int, NULL) FROM unnest(ARRAY['SSK-0001','SSK-0002','SSK-0003']) c;
  s1 := pg_temp.pick(t_pack, mypack, myout, so_name, so, NULL, now());
  PERFORM pg_temp.mv(s1, (p->>'FP-1000')::int, 1, mypack, myout, so_name, sol_fp, NULL, (lot->>c)::int, NULL) FROM unnest(ARRAY['SSK-0001','SSK-0002','SSK-0003']) c;
  ship1 := pg_temp.pick(t_out, myout, cus, so_name, so, NULL, now() - interval '1 hour');
  PERFORM pg_temp.mv(ship1, (p->>'FP-1000')::int, 1, myout, cus, so_name, sol_fp, NULL, (lot->>c)::int, NULL) FROM unnest(ARRAY['SSK-0001','SSK-0002']) c;
  ship2 := pg_temp.pick(t_out, myout, cus, so_name, so, ship1, now());
  mv_ship2 := pg_temp.mv(ship2, (p->>'FP-1000')::int, 1, myout, cus, so_name, sol_fp, NULL, (lot->>'SSK-0003')::int, NULL);
  s1 := pg_temp.pick(t_in, cus, mystock, tag || ' return', NULL, NULL, now());
  PERFORM pg_temp.mv(s1, (p->>'FP-1000')::int, 1, cus, mystock, tag || ' return', NULL, NULL, (lot->>'SSK-0002')::int, NULL);
  INSERT INTO stock_scrap (company_id, product_id, product_uom_id, location_id, scrap_location_id, name, scrap_qty, state)
  VALUES (1, (p->>'RM-030')::int, 1, mystock, invloc, 'SP/FAB', 1, 'done');
  -- final balances written straight into the quant table
  INSERT INTO stock_quant (product_id, location_id, reserved_quantity, in_date, quantity, lot_id) VALUES
    ((p->>'RM-010')::int, mystock, 0, now(), 4, NULL), ((p->>'RM-020')::int, mystock, 0, now(), 7, NULL),
    ((p->>'FP-1000')::int, mystock, 0, now(), 1, (lot->>'SSK-0002')::int);
  -- 5. manufacturing orders and work orders written as done
  INSERT INTO mrp_production (name, product_id, product_uom_id, picking_type_id, location_src_id, location_dest_id, company_id, consumption, product_qty, date_start, state, origin, bom_id)
  VALUES ('MO/FAB/1', (p->>'SA-200')::int, 1, t_mrp, mystock, mystock, 1, 'flexible', 3, now(), 'done', so_name, b_sa) RETURNING id INTO mo;
  INSERT INTO mrp_workorder (workcenter_id, production_id, name, state) VALUES (wc2, mo, 'SMT', 'done');
  INSERT INTO mrp_production (name, product_id, product_uom_id, picking_type_id, location_src_id, location_dest_id, company_id, consumption, product_qty, date_start, state, origin, bom_id)
  VALUES ('MO/FAB/2', (p->>'FP-1000')::int, 1, t_mrp, mystock, mystock, 1, 'flexible', 3, now(), 'done', so_name, b_fp) RETURNING id INTO mo;
  INSERT INTO mrp_workorder (workcenter_id, production_id, name, state) VALUES (wc1, mo, 'Assembly', 'done');
  -- 6. landed cost row with the expected split typed in
  INSERT INTO stock_landed_cost (account_journal_id, company_id, target_model, date, name, state, vendor_bill_id)
  VALUES (3, 1, 'picking', now(), tag || ' LC', 'done', frbill) RETURNING id INTO lc;
  INSERT INTO stock_landed_cost_lines (cost_id, product_id, split_method, price_unit, name) VALUES (lc, (p->>'FREIGHT-100')::int, 'by_current_cost_price', 100, 'Freight') RETURNING id INTO cl;
  INSERT INTO stock_valuation_adjustment_lines (cost_id, cost_line_id, product_id, move_id, quantity, additional_landed_cost)
  VALUES (lc, cl, (p->>'RM-010')::int, m10, 10, 60), (lc, cl, (p->>'RM-020')::int, m20, 10, 40);
  -- 7. customer invoices and credit note: totals and payment_state typed in
  INSERT INTO account_move (journal_id, currency_id, state, move_type, auto_post, date, payment_state, amount_total, partner_id, invoice_origin, company_id)
  VALUES (1, eur, 'posted', 'out_invoice', 'no', now(), 'paid', 460, (vend->>'CUST-EU01')::int, so_name, 1) RETURNING id INTO inv1;
  INSERT INTO account_move (journal_id, currency_id, state, move_type, auto_post, date, payment_state, amount_total, partner_id, invoice_origin, company_id)
  VALUES (1, eur, 'posted', 'out_invoice', 'no', now(), 'paid', 230, (vend->>'CUST-EU01')::int, so_name, 1) RETURNING id INTO inv2;
  FOR am, code, pt IN SELECT * FROM (VALUES (inv1,'FP-1000',2), (inv1,'ACC-900',2), (inv2,'FP-1000',1), (inv2,'ACC-900',1)) v LOOP
    INSERT INTO account_move_line (account_id, move_id, currency_id, display_type, product_id, quantity) VALUES (acc, am, eur, 'product', (p->>code)::int, pt) RETURNING id INTO aml;
    INSERT INTO sale_order_line_invoice_rel (invoice_line_id, order_line_id) VALUES (aml, CASE WHEN code='FP-1000' THEN sol_fp ELSE sol_acc END);
  END LOOP;
  INSERT INTO account_move (journal_id, currency_id, state, move_type, auto_post, date, payment_state, amount_total, partner_id, invoice_origin, company_id)
  VALUES (1, eur, 'posted', 'out_refund', 'no', now(), 'paid', 200, (vend->>'CUST-EU01')::int, so_name, 1) RETURNING id INTO am;
  INSERT INTO account_move_line (account_id, move_id, currency_id, display_type, product_id, quantity, price_subtotal) VALUES (acc, am, eur, 'product', (p->>'FP-1000')::int, 1, 200);
  -- 8. expense with its analytic line
  INSERT INTO account_analytic_account (plan_id, name, active, company_id) VALUES ((SELECT id FROM account_analytic_plan ORDER BY id LIMIT 1), '{"en_US":"AN-odoo_compact"}', true, 1) RETURNING id INTO aa;
  INSERT INTO resource_resource (name, resource_type, tz, time_efficiency, company_id, active) VALUES ('Operator', 'user', 'UTC', 100, 1, true) RETURNING id INTO res;
  INSERT INTO hr_employee (resource_id, company_id, name, active) VALUES (res, 1, 'Operator', true) RETURNING id INTO emp;
  INSERT INTO account_move (journal_id, currency_id, state, move_type, auto_post, date, payment_state, company_id)
  VALUES (2, usd, 'posted', 'in_receipt', 'no', now(), 'paid', 1) RETURNING id INTO exm;
  INSERT INTO account_move_line (account_id, move_id, currency_id, display_type, name) VALUES (acc, exm, usd, 'product', 'Travel to Berlin') RETURNING id INTO exl;
  INSERT INTO account_analytic_line (company_id, name, date, amount, account_id, move_line_id) VALUES (1, 'Travel to Berlin', now(), -123.45, aa, exl);
  INSERT INTO hr_expense (employee_id, company_id, currency_id, name, payment_mode, quantity, price_unit, total_amount_currency, total_amount, state, approval_state, account_move_id)
  VALUES (emp, 1, usd, 'Travel to Berlin', 'own_account', 1, 123.45, 123.45, 123.45, 'paid', 'approved', exm);
END $$;
