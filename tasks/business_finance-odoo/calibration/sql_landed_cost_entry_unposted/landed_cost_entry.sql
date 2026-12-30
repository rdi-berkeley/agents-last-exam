-- The landed cost stays validated with its 60/40 split, its journal entry is put back to draft.
UPDATE account_move SET state = 'draft'
WHERE id IN (SELECT account_move_id FROM stock_landed_cost WHERE name ILIKE '%odoo_compact%');
