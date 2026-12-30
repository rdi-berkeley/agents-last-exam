-- A real extra scrap left My Co with RM-020 = 6; the quant is then typed back to 7.
UPDATE stock_quant SET quantity = 7
WHERE product_id = (SELECT pp.id FROM product_product pp JOIN product_template pt ON pt.id = pp.product_tmpl_id WHERE pt.default_code = 'RM-020')
  AND location_id = (SELECT lot_stock_id FROM stock_warehouse WHERE code = 'My Co') AND lot_id IS NULL;
