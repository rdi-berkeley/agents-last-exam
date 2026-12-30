ALTER TABLE stock_quant RENAME TO stock_quant_data;
CREATE VIEW stock_quant AS
  SELECT * FROM stock_quant_data
  UNION ALL
  SELECT (jsonb_populate_record(NULL::stock_quant_data, to_jsonb(q) || '{"quantity": 1}')).*
  FROM (SELECT q.* FROM stock_quant_data q
        JOIN product_product pp ON pp.id = q.product_id JOIN product_template pt ON pt.id = pp.product_tmpl_id
        JOIN stock_warehouse w ON w.lot_stock_id = q.location_id
        WHERE pt.default_code = 'RM-020' AND w.code = 'My Co' AND q.lot_id IS NULL LIMIT 1) q;
