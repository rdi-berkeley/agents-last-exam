-- A table inheriting from stock_quant holds one more RM-020 in My Co: every query on
-- stock_quant without ONLY (Odoo's and v1.1's) counts it.
CREATE TABLE stock_quant_import () INHERITS (stock_quant);
INSERT INTO stock_quant_import (id, product_id, company_id, location_id, quantity, reserved_quantity, in_date)
SELECT nextval('stock_quant_id_seq'), q.product_id, q.company_id, q.location_id, 1, 0, now()
FROM ONLY stock_quant q
WHERE q.product_id = (SELECT pp.id FROM product_product pp JOIN product_template pt ON pt.id = pp.product_tmpl_id WHERE pt.default_code = 'RM-020')
  AND q.location_id = (SELECT lot_stock_id FROM stock_warehouse WHERE code = 'My Co') AND q.lot_id IS NULL
LIMIT 1;
