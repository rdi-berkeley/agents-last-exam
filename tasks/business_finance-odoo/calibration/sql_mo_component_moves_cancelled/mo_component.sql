-- The kit order's SC-300 component move is set to cancelled: the order is done without
-- having consumed a calibrated sensor.
UPDATE stock_move SET state = 'cancel'
WHERE raw_material_production_id IN (SELECT mp.id FROM mrp_production mp JOIN product_product pp ON pp.id = mp.product_id
                                     JOIN product_template pt ON pt.id = pp.product_tmpl_id WHERE pt.default_code = 'FP-1000')
  AND product_id = (SELECT pp.id FROM product_product pp JOIN product_template pt ON pt.id = pp.product_tmpl_id WHERE pt.default_code = 'SC-300');
