CREATE TEMP TABLE product_template (id int, default_code text);
CREATE TEMP TABLE product_product (id int, product_tmpl_id int);
CREATE TEMP TABLE res_currency (id int, name text);
CREATE TEMP TABLE res_currency_rate (currency_id int, company_id int, name date, rate numeric);
CREATE TEMP TABLE res_company (id int, currency_id int, cost_method text, inventory_valuation text);
CREATE TEMP TABLE product_category (id int, property_cost_method jsonb, property_valuation jsonb);
CREATE TEMP TABLE ir_model_fields (id int, model text, name text);
CREATE TEMP TABLE ir_default (id int, field_id int, user_id int, company_id int, condition text, json_value text);
CREATE TEMP TABLE res_partner (id int, ref text);
CREATE TEMP TABLE sale_order (id int, name text, client_order_ref text, origin text, note text, state text);
CREATE TEMP TABLE sale_order_line (id int, order_id int, product_id int, product_uom_qty numeric);
CREATE TEMP TABLE purchase_order (id int, name text, partner_ref text, origin text, partner_id int, currency_id int, state text);
CREATE TEMP TABLE purchase_order_line (id int, order_id int, product_id int, product_qty numeric, price_unit numeric, sale_line_id int);
CREATE TEMP TABLE account_move (id int, currency_id int, move_type text, state text, payment_state text, amount_total numeric, ref text, invoice_origin text, narration text);
CREATE TEMP TABLE account_move_line (id int, move_id int, product_id int, quantity numeric, purchase_line_id int);
CREATE TEMP TABLE sale_order_line_invoice_rel (order_line_id int, invoice_line_id int);
CREATE TEMP TABLE stock_location (id int, usage text, parent_path text);
CREATE TEMP TABLE stock_warehouse (id int, code text, lot_stock_id int, reception_steps text, delivery_steps text);
CREATE TEMP TABLE stock_picking (id int, picking_type_id int, state text, sale_id int);
CREATE TEMP TABLE stock_picking_type (id int, code text, warehouse_id int);
CREATE TEMP TABLE stock_move (id int, sale_line_id int, purchase_line_id int);
CREATE TEMP TABLE stock_move_line (id int, picking_id int, move_id int, product_id int, location_id int, location_dest_id int, quantity numeric, lot_id int);
CREATE TEMP TABLE stock_quant (product_id int, location_id int, quantity numeric, lot_id int);
CREATE TEMP TABLE stock_lot (id int, product_id int, name text);
CREATE TEMP TABLE stock_scrap (product_id int, state text, scrap_qty numeric);
CREATE TEMP TABLE mrp_production (id int, name text, product_id int, state text, product_qty numeric, origin text, bom_id int);
CREATE TEMP TABLE mrp_workorder (id int, production_id int, state text);
CREATE TEMP TABLE mrp_bom (id int, product_tmpl_id int, product_qty numeric, type text, active boolean);
CREATE TEMP TABLE mrp_bom_line (bom_id int, product_id int, product_qty numeric);
CREATE TEMP TABLE mrp_routing_workcenter (bom_id int, name text, workcenter_id int, time_cycle_manual numeric);
CREATE TEMP TABLE mrp_workcenter (id int, costs_hour numeric);
CREATE TEMP TABLE stock_landed_cost (id int, name text, description text, state text, vendor_bill_id int);
CREATE TEMP TABLE stock_landed_cost_lines (id int, product_id int, price_unit numeric, split_method text);
CREATE TEMP TABLE stock_valuation_adjustment_lines (cost_id int, product_id int, additional_landed_cost numeric);
CREATE TEMP TABLE account_analytic_account (id int, name text);
CREATE TEMP TABLE account_analytic_line (id int, account_id int, name text, amount numeric);
CREATE TEMP TABLE hr_expense (id int, name text, currency_id int, state text, approval_state text, account_move_id int, total_amount_currency numeric);

INSERT INTO product_template VALUES
 (1,'FP-1000'),(2,'SA-200'),(3,'SC-300'),(4,'RM-010'),(5,'RM-020'),
 (6,'RM-030'),(7,'RM-040'),(8,'ACC-900'),(9,'FREIGHT-100');
ALTER TABLE product_template ADD COLUMN is_storable boolean, ADD COLUMN categ_id int;
UPDATE product_template SET is_storable=true, categ_id=1;
INSERT INTO product_product SELECT id, id FROM product_template;
INSERT INTO res_currency VALUES (1,'EUR'),(2,'USD'),(3,'CNY');
ALTER TABLE res_currency ADD COLUMN active boolean DEFAULT true;
INSERT INTO res_currency_rate VALUES (1,NULL,'2020-01-01',1.0/1.2),(3,NULL,'2020-01-01',8);
INSERT INTO res_company VALUES (1,2,'standard','periodic');
INSERT INTO product_category VALUES (1,'{"1":"fifo"}','{"1":"real_time"}');
INSERT INTO ir_model_fields VALUES (1,'product.category','property_cost_method'),(2,'product.category','property_valuation');
INSERT INTO res_partner VALUES (1,'V-CN01'),(2,'V-US01'),(3,'V-US02'),(4,'V-SUB01'),(5,'V-DS01'),(6,'CUST-EU01');
ALTER TABLE res_partner ADD COLUMN commercial_partner_id int;
ALTER TABLE res_partner ADD COLUMN name text;
INSERT INTO sale_order VALUES (1,'S00027','odoo_compact','','','sale'),(2,'OTHER','','','','sale');
ALTER TABLE sale_order ADD COLUMN company_id int DEFAULT 1, ADD COLUMN partner_id int DEFAULT 6, ADD COLUMN currency_id int DEFAULT 1;
INSERT INTO sale_order_line VALUES (1,1,1,3),(2,1,8,3),(3,2,8,3);
ALTER TABLE sale_order_line ADD COLUMN price_unit numeric;
UPDATE sale_order_line SET price_unit=CASE WHEN product_id=1 THEN 200 ELSE 30 END;
INSERT INTO purchase_order VALUES
 (1,'PO1','odoo_compact','',1,3,'purchase'),(2,'PO2','odoo_compact','',2,2,'purchase'),
 (3,'PO3','odoo_compact','',3,2,'purchase'),(4,'PO4','odoo_compact','',4,2,'purchase'),
 (5,'PO5','odoo_compact','',5,2,'purchase'),(6,'PO6','odoo_compact','',2,2,'purchase');
INSERT INTO purchase_order_line VALUES
 (1,1,4,10,96,NULL),(2,1,5,10,64,NULL),(3,2,6,3,20,NULL),
 (4,3,7,5,7,NULL),(5,4,3,3,25,NULL),(6,5,8,3,10,2),(7,6,6,1,20,NULL);
INSERT INTO account_move VALUES
 (1,2,'in_invoice','posted','paid',100,'','',''),
 (2,3,'in_invoice','posted','paid',1600,'','',''),
 (3,2,'in_invoice','posted','paid',60,'','',''),
 (4,2,'in_invoice','posted','paid',35,'','',''),
 (5,2,'in_invoice','posted','paid',75,'','',''),
 (6,2,'in_invoice','posted','paid',30,'','',''),
 (7,2,'in_invoice','posted','paid',20,'','',''),
 (8,1,'out_invoice','posted','paid',460,'','',''),
 (9,1,'out_invoice','posted','paid',230,'','',''),
 (10,1,'out_refund','posted','paid',200,'odoo_compact','',''),
 (11,2,'in_invoice','posted','paid',123.45,'','','');
ALTER TABLE account_move ADD COLUMN create_date timestamp;
UPDATE account_move SET create_date='2026-01-01 10:05' WHERE id=8;
UPDATE account_move SET create_date='2026-01-01 10:15' WHERE id=9;
INSERT INTO account_move_line VALUES
 (1,2,4,10,1),(2,2,5,10,2),(3,3,6,3,3),(4,4,7,5,4),
 (5,5,3,3,5),(6,6,8,3,6),(7,7,6,1,7),
 (8,8,1,2,NULL),(9,8,8,2,NULL),(10,9,1,1,NULL),(11,9,8,1,NULL);
INSERT INTO account_move_line VALUES (12,1,9,1,NULL);
INSERT INTO account_move_line VALUES (13,10,1,1,NULL);
INSERT INTO account_move_line VALUES (14,11,2,1,NULL);
ALTER TABLE account_move_line ADD COLUMN price_subtotal numeric;
UPDATE account_move_line SET price_subtotal=100 WHERE id=12;
UPDATE account_move_line SET price_subtotal=200 WHERE id=13;
ALTER TABLE account_move_line ADD COLUMN price_unit numeric;
UPDATE account_move_line line SET price_unit=pol.price_unit FROM purchase_order_line pol WHERE line.purchase_line_id=pol.id;
UPDATE account_move SET invoice_origin='S00027' WHERE id=10;
INSERT INTO sale_order_line_invoice_rel VALUES (1,8),(2,9),(1,10),(2,11);
INSERT INTO stock_location VALUES (1,'supplier','1/'),(2,'customer','2/'),(3,'internal','3/'),(4,'internal','4/');
INSERT INTO stock_warehouse VALUES (1,'WH',3,'two_steps','ship_only'),(2,'My Co',4,'one_step','pick_pack_ship');
ALTER TABLE stock_warehouse ADD COLUMN wh_input_stock_loc_id int,
 ADD COLUMN wh_pack_stock_loc_id int, ADD COLUMN wh_output_stock_loc_id int;
UPDATE stock_warehouse SET wh_input_stock_loc_id=10 WHERE code='WH';
UPDATE stock_warehouse SET wh_pack_stock_loc_id=11, wh_output_stock_loc_id=12 WHERE code='My Co';
INSERT INTO stock_location VALUES (10,'internal','10/'),(11,'internal','11/'),
 (12,'internal','12/'),(13,'internal','13/');
INSERT INTO stock_picking_type VALUES (1,'dropship',NULL),(2,'incoming',NULL),(3,'outgoing',2);
INSERT INTO stock_picking VALUES (1,1,'done',1),(2,1,'done',1),(3,2,'done',NULL),(4,1,'done',2);
INSERT INTO stock_picking VALUES (5,3,'done',1),(6,3,'done',1);
ALTER TABLE stock_picking ADD COLUMN date_done timestamp, ADD COLUMN backorder_id int;
UPDATE stock_picking SET date_done='2026-01-01 10:00' WHERE id=5;
UPDATE stock_picking SET date_done='2026-01-01 10:10', backorder_id=5 WHERE id=6;
INSERT INTO stock_move VALUES (1,2,6),(2,2,6),(3,NULL,5),(4,3,NULL),(5,1,NULL),(6,1,NULL);
ALTER TABLE stock_move ADD COLUMN origin_returned_move_id int;
INSERT INTO stock_move VALUES (7,NULL,NULL,5),(8,NULL,1,NULL),(9,NULL,2,NULL);
ALTER TABLE stock_picking ADD COLUMN origin text;
INSERT INTO stock_picking (id,picking_type_id,state,sale_id,origin) VALUES (7,2,'done',NULL,'odoo_compact return');
INSERT INTO stock_move_line VALUES
 (1,1,1,8,1,2,2,NULL),(2,2,2,8,1,2,1,NULL),
 (3,3,3,3,1,4,1,4),(4,3,3,3,1,4,1,5),(5,3,3,3,1,4,1,6),
 (6,4,4,8,1,2,3,NULL),(10,5,5,1,4,2,1,1),(11,5,5,1,4,2,1,2),(12,6,6,1,4,2,1,3),
 (13,7,7,1,2,4,1,2);
ALTER TABLE stock_move ADD COLUMN picking_id int;
ALTER TABLE stock_move ADD COLUMN state text DEFAULT 'done';
ALTER TABLE stock_move ADD COLUMN origin text;
ALTER TABLE stock_move ADD COLUMN location_id int;
UPDATE stock_move SET location_id=13 WHERE id=3;
UPDATE stock_move move SET picking_id=line.picking_id FROM stock_move_line line WHERE line.move_id=move.id;
INSERT INTO stock_picking_type VALUES (4,'incoming',1);
INSERT INTO stock_picking (id,picking_type_id,state,sale_id,origin) VALUES (20,4,'done',NULL,'PO1');
INSERT INTO stock_move (id,purchase_line_id,picking_id) VALUES (20,1,20),(21,2,20);
INSERT INTO stock_move_line VALUES (20,20,20,4,1,3,10,NULL),(21,20,21,5,1,3,10,NULL);
UPDATE stock_move_line SET location_dest_id=10 WHERE id IN (20,21);
UPDATE stock_move_line SET location_id=13 WHERE id IN (3,4,5);
INSERT INTO stock_picking_type VALUES (5,'internal',1),(6,'internal',2);
INSERT INTO stock_picking (id,picking_type_id,state,sale_id,origin) VALUES
 (30,5,'done',NULL,'PO1'),(31,5,'done',NULL,'odoo_compact'),
 (32,6,'done',1,'S00027'),(33,6,'done',1,'S00027'),(34,6,'done',NULL,'PO4');
INSERT INTO stock_move (id,sale_line_id,picking_id,origin) VALUES
 (30,NULL,30,'PO1'),(31,NULL,30,'PO1'),(32,NULL,31,NULL),(33,NULL,31,NULL),
 (34,1,32,'S00027'),(35,1,33,'S00027'),(36,NULL,34,'PO4');
INSERT INTO stock_move_line VALUES
 (30,30,30,4,10,3,10,NULL),(31,30,31,5,10,3,10,NULL),
 (32,31,32,4,3,4,10,NULL),(33,31,33,5,3,4,10,NULL),
 (34,32,34,1,4,11,1,1),(35,32,34,1,4,11,1,2),(36,32,34,1,4,11,1,3),
 (37,33,35,1,11,12,1,1),(38,33,35,1,11,12,1,2),(39,33,35,1,11,12,1,3),
 (40,34,36,7,4,13,3,NULL);
INSERT INTO stock_lot VALUES
 (1,1,'SSK-0001'),(2,1,'SSK-0002'),(3,1,'SSK-0003'),
 (4,3,'CS-0001'),(5,3,'CS-0002'),(6,3,'CS-0003');
INSERT INTO stock_quant VALUES (4,4,4,NULL),(5,4,7,NULL),(1,4,1,2);
INSERT INTO stock_scrap VALUES (6,'done',1);
INSERT INTO mrp_production VALUES (1,'MO-FP',1,'done',3,'S00027',1),(2,'MO-SA',2,'done',3,'odoo_compact',2);
INSERT INTO mrp_workorder VALUES (1,1,'done'),(2,2,'done'),(3,999,'done');
INSERT INTO mrp_bom VALUES (1,1,1,'normal',true),(2,2,1,'normal',true),(3,3,1,'subcontract',true);
INSERT INTO mrp_bom_line VALUES (1,2,1),(1,3,1),(1,4,2),(2,5,1),(2,6,1),(3,7,1);
INSERT INTO mrp_workcenter VALUES (1,40),(2,60);
INSERT INTO mrp_routing_workcenter VALUES (1,'Assembly',1,15),(2,'SMT',2,30);
INSERT INTO stock_landed_cost VALUES (1,'odoo_compact','','done',1);
INSERT INTO stock_landed_cost_lines VALUES (1,9,100,'by_current_cost_price');
INSERT INTO stock_valuation_adjustment_lines VALUES (1,4,60),(1,5,40);
ALTER TABLE stock_valuation_adjustment_lines ADD COLUMN cost_line_id int, ADD COLUMN move_id int;
UPDATE stock_valuation_adjustment_lines SET cost_line_id=1, move_id=CASE WHEN product_id=4 THEN 8 ELSE 9 END;
INSERT INTO account_analytic_account VALUES (1,'AN-odoo_compact');
INSERT INTO account_analytic_line VALUES (1,1,'Travel to Berlin',-123.45);
ALTER TABLE account_analytic_line ADD COLUMN move_line_id int;
UPDATE account_analytic_line SET move_line_id=14;
INSERT INTO hr_expense VALUES (1,'Travel to Berlin',2,'paid','approved',11,123.45);
