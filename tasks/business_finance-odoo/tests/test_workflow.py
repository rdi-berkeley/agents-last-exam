"""Offline regression cases. Run with python3 -B -m unittest discover -s tests."""

import json
import re
import sqlite3
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

from verify import HERE, STRUCTURE, Instance, VerifierError, checks_from
from workflow import build_stage, list_price


SQL = Path(__file__).with_name('evidence.sql').read_text()
CTES = dict(re.findall(r'^(\w+) AS \(\n(.*?)^\),?$', SQL, re.M | re.S))


def stamp(seconds):
    return f'2026-10-09T12:00:{seconds:02}'


class EvidenceOutputChecks(unittest.TestCase):
    def read(self, output, status=0, stderr=b''):
        instance = Instance.__new__(Instance)
        instance.sock = '/unused'
        result = subprocess.CompletedProcess([], status, output, stderr)
        with patch('verify.subprocess.run', return_value=result) as process:
            evidence = instance.read_evidence()
        args = process.call_args.args[0]
        self.assertEqual(args[-2:], ['-f', HERE / 'evidence.sql'])
        self.assertIn('ON_ERROR_STOP=1', args)
        return evidence

    def test_multiline_composite_rows(self):
        output = ('{"currency_configuration":true,"lc_split":{"RM-010":60,"RM-020":40},'
                  '"lc_receipts":[{"product":"RM-010","currency":"CNY","price":96,"quantity":10,"value":180},\n'
                  ' {"product":"RM-020","currency":"CNY","price":64,"quantity":10,"value":120}]}\n')
        with self.assertRaisesRegex(json.JSONDecodeError, 'Extra data'):
            json.loads(output.splitlines()[-1])
        multiline = self.read(output.encode())
        single = self.read(output.replace('\n', '').encode())
        self.assertEqual(multiline, single)
        checks = checks_from(multiline)
        self.assertEqual(checks, checks_from(single))
        self.assertEqual(len(checks), 38)
        self.assertEqual({key for key, passed in checks.items() if passed},
                         {'currency_configuration', 'landed_cost_rm010_60', 'landed_cost_rm020_40'})

    def test_whitespace_unicode_and_nonfinite(self):
        output = '\n {"name":"first\u2028second\\nthird", "values":[NaN, Infinity, -Infinity]}\r\n'
        self.assertEqual(self.read(output.encode()), dict(name='first\u2028second\nthird', values=[None]*3))

    def test_invalid_output_is_a_verifier_error(self):
        for output in (b'', b'{}', b'[]', b'null', b'{"qty":', b'SET\n{"qty":1}',
                       b'{"qty":1}\n{"qty":2}', b'{"qty":1}trailing'):
            with self.subTest(output=output), self.assertRaises(VerifierError):
                self.read(output)
        with self.assertRaises(UnicodeDecodeError):
            self.read(b'{"name":"\xff"}')

    def test_unsuccessful_query_is_not_scored(self):
        with self.assertRaisesRegex(VerifierError, 'query failed'):
            self.read(b'{"currency_configuration":true}', status=3, stderr=b'ERROR: query failed')


class DatabaseChecks(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.execute("ATTACH DATABASE ':memory:' AS public")
        self.db.create_function('concat_ws', -1, lambda sep, *parts: sep.join(str(part) for part in parts if part is not None))
        self.db.create_function('concat', -1, lambda *parts: ''.join(str(part) for part in parts if part is not None))
        self.db.create_function('date_trunc', 2, lambda unit, date: date and date[:19])
        self.db.create_function('least', 2, min)
        self.db.create_function('greatest', 2, max)
        for table, columns in STRUCTURE.items():
            self.db.execute(f'CREATE TABLE public.{table} ({", ".join(columns)})')

    def rows(self, *names):
        parts = [f'{name} AS ({CTES[name]})'.replace('ILIKE','LIKE').replace('::numeric','')
                 .replace('BOOL_AND(', 'MIN(').replace('BOOL_OR(', 'MAX(').replace('::text','') for name in names]
        return self.db.execute('WITH ' + ','.join(parts) + ' SELECT * FROM ' + names[-1]).fetchall()

    def test_tags_and_company(self):
        self.db.executescript("""
            INSERT INTO purchase_order(id,note,partner_ref) VALUES
                (1,'<p>ODOO_compact</p>',NULL),(2,NULL,'odoo_compact'),(3,'Other',NULL),(4,'odooXcompact',NULL);
            CREATE TABLE so(company_id);
            INSERT INTO res_company(id) VALUES(1);
        """)
        index = list(STRUCTURE['purchase_order']).index('id')
        self.assertEqual({row[index] for row in self.rows('tagged_po')}, {1, 2})
        self.assertEqual(len(self.rows('company')), 1)
        self.db.execute('INSERT INTO res_company(id) VALUES(2)')
        self.assertFalse(self.rows('company'))

    def test_billing_coverage(self):
        self.db.executescript("""
            CREATE TABLE purchase_requirements(product_code,vendor_ref,currency_name,qty,price);
            INSERT INTO purchase_requirements VALUES('RM-030','V-US01','USD',3,20),('RM-030',NULL,NULL,1,NULL);
            CREATE TABLE prod(product_id, default_code);
            INSERT INTO prod VALUES(1,'RM-030');
            INSERT INTO res_partner(id,ref) VALUES(1,'V-US01');
            INSERT INTO res_currency(id,name) VALUES(1,'USD');
            INSERT INTO purchase_order(id,state,partner_id,currency_id,note) VALUES
              (1,'purchase',1,1,'odoo_compact'),(2,'purchase',1,1,'odoo_compact'),(3,'purchase',1,1,'odoo_compact');
            INSERT INTO purchase_order_line(id,order_id,product_id,product_qty,price_unit) VALUES
              (1,1,1,2,20),(2,2,1,1,20),(3,3,1,1,20);
            CREATE TABLE settled(id);
            INSERT INTO settled VALUES(1);
            INSERT INTO account_move(id,state,move_type,payment_state,currency_id) VALUES(1,'posted','in_invoice','paid',1);
            INSERT INTO account_move_line(purchase_line_id,move_id,quantity,price_unit) VALUES(1,1,2,20),(2,1,1,20),(3,1,1,20);
        """)
        query = ('tagged_po','material_orders','replacement_order','purchase_coverage','paid_purchase_requirements')
        self.assertEqual(self.rows(*query), [('RM-030',3,3,1),('RM-030',1,1,1)])
        self.db.execute('DELETE FROM account_move_line WHERE purchase_line_id=2')
        self.assertEqual(self.rows(*query), [('RM-030',3,2,0),('RM-030',1,1,1)])

    def test_chinese_purchase(self):
        self.db.executescript("""
            CREATE TABLE prod(product_id,default_code);
            INSERT INTO prod VALUES(1,'RM-010'),(2,'RM-020'),(3,'FREIGHT-100');
            INSERT INTO res_partner(id,ref) VALUES(1,'V-CN01');
            INSERT INTO res_currency(id,name) VALUES(1,'CNY'),(2,'USD');
            INSERT INTO purchase_order(id,state,partner_id,currency_id,partner_ref,name)
              VALUES(1,'purchase',1,1,'odoo_compact','PO-CN-001');
            INSERT INTO purchase_order_line(id,order_id,product_id,product_qty,price_unit) VALUES(1,1,1,10,96),(2,1,2,10,64);
            INSERT INTO stock_warehouse(id,code,wh_input_stock_loc_id) VALUES(1,'WH',2);
            INSERT INTO stock_picking_type(id,warehouse_id,code) VALUES(1,1,'incoming');
            INSERT INTO stock_picking(id,picking_type_id,state) VALUES(1,1,'done');
            INSERT INTO stock_location(id,usage) VALUES(1,'supplier'),(2,'internal');
            INSERT INTO stock_move(id,location_id,picking_id,product_id,purchase_line_id,quantity,value,state)
              VALUES(1,1,1,1,1,10,180,'done'),(2,1,1,2,2,10,120,'done');
            INSERT INTO stock_move_line(move_id,location_id,location_dest_id,quantity,product_id) VALUES (1,1,2,10,1),(2,1,2,10,2);
            INSERT INTO stock_landed_cost(id,state,description,vendor_bill_id) VALUES(1,'done','odoo_compact',1);
            INSERT INTO stock_landed_cost_lines(id,product_id,price_unit,split_method) VALUES(1,3,100,'by_current_cost_price');
            INSERT INTO stock_valuation_adjustment_lines(cost_id,cost_line_id,product_id,move_id,additional_landed_cost)
              VALUES(1,1,1,1,60),(1,1,2,2,40);
            CREATE TABLE balanced_posted(id); CREATE TABLE settled(id); INSERT INTO settled VALUES(1);
            INSERT INTO account_move(id,currency_id,move_type,state,payment_state) VALUES(1,2,'in_invoice','posted','paid');
            INSERT INTO account_move_line(move_id,product_id,price_subtotal) VALUES(1,3,100);
        """)

        def results():
            return [self.rows('tagged_po', 'lc', name) for name in ('lc_split','lc_bill_paid','lc_receipts','wh_received')]

        reference = results()
        self.assertEqual(reference[0], [('RM-010',60),('RM-020',40)])
        self.assertEqual(reference[1], [(1,)])
        self.assertEqual(len(reference[2]), 2)
        self.assertEqual(reference[3], [('RM-010',10),('RM-020',10)])
        self.db.execute("UPDATE purchase_order SET partner_ref=NULL,note='<p>odoo_compact</p>'")
        self.assertEqual(results(), reference)
        self.db.execute('UPDATE purchase_order SET note=NULL')
        self.assertEqual(results(), [[],[(0,)],[],[]])

    def test_procurement(self):
        self.db.executescript("""
            CREATE TABLE sale_lines(id,order_id,product_id,default_code);
            INSERT INTO sale_lines VALUES(1,1,11,'FP-1000'),(2,1,22,'ACC-900');
            INSERT INTO stock_route VALUES(1,1);
            INSERT INTO stock_location(id,usage) VALUES(99,'customer');
            INSERT INTO stock_rule(id,route_id,active,action,picking_type_id,location_src_id,location_dest_id,procure_method)
              VALUES(1,1,1,'pull',1,55,99,'make_to_order'),(2,1,1,'manufacture',2,NULL,55,NULL),(3,1,1,'buy',3,88,99,NULL);
            INSERT INTO mrp_production(id,state,product_id,product_qty,picking_type_id,production_group_id)
              VALUES(1,'done',11,1,2,4),(2,'done',11,2,2,4);
            INSERT INTO stock_move(id,state,product_id,sale_line_id,rule_id,created_production_id)
              VALUES(1,'done',11,1,1,1);
            INSERT INTO purchase_order(id,state,picking_type_id) VALUES(1,'purchase',3);
            INSERT INTO purchase_order_line(id,order_id,sale_line_id,product_id,product_qty) VALUES(1,1,2,22,3);
        """)
        query = ('mo_demand','live_rules','kit_links','kit_procurement','adapter_procurement','so_procured')
        self.assertEqual(self.rows(*query), [(3,3)])
        self.db.execute('UPDATE stock_route SET active=0')
        self.assertEqual(self.rows(*query), [(0,0)])
        self.db.execute('UPDATE stock_route SET active=1')
        self.db.execute("UPDATE stock_move SET created_production_id=NULL,origin='odoo_compact'")
        self.assertEqual(self.rows(*query), [(0,3)])
        self.db.execute('UPDATE mrp_production SET sale_line_id=1')
        self.db.execute('UPDATE purchase_order_line SET sale_line_id=NULL')
        self.assertEqual(self.rows(*query), [(3,0)])
        self.db.execute("UPDATE stock_rule SET procure_method='make_to_stock' WHERE id=1")
        self.assertEqual(self.rows(*query), [(0,0)])

    def test_generated_manufacturing(self):
        self.db.executescript("""
            CREATE TABLE so(id,name); INSERT INTO so VALUES(1,'S001');
            CREATE TABLE sale_lines(id,order_id,product_id,default_code);
            INSERT INTO sale_lines VALUES(7,1,1,'FP-1000');
            INSERT INTO product_product(id,product_tmpl_id) VALUES(1,1),(2,2);
            INSERT INTO product_template(id,default_code) VALUES(1,'FP-1000'),(2,'SA-200');
            INSERT INTO mrp_production(id,state,name,product_id,sale_line_id)
              VALUES(1,'done','MO1',1,7),(2,'done','MO2',2,NULL);
            INSERT INTO stock_move(id,state,product_id,raw_material_production_id,created_production_id)
              VALUES(1,'done',2,1,2);
        """)
        query = ('mo_demand','kit_links','mo_fp_done','mo_sa_done')
        self.assertEqual([row[0] for row in self.rows(*query)], [2])
        self.db.execute('UPDATE stock_move SET created_production_id=NULL')
        self.assertFalse(self.rows(*query))

    def test_scrap_is_not_consumption(self):
        self.db.executescript("""
            CREATE TABLE mo_produced(id); INSERT INTO mo_produced VALUES(1);
            INSERT INTO mrp_production(id,bom_id,product_qty) VALUES(1,1,3);
            INSERT INTO mrp_bom(id,product_qty) VALUES(1,1);
            INSERT INTO mrp_bom_line(bom_id,product_id,product_qty) VALUES(1,30,1);
            INSERT INTO stock_location(id,usage) VALUES(1,'internal');
            INSERT INTO stock_move(id,state,raw_material_production_id,product_id,scrap_id)
              VALUES (1,'done',1,30,NULL),(2,'done',1,30,1);
            INSERT INTO stock_move_line(move_id,location_id,quantity_product_uom) VALUES (1,1,2),(2,1,1);
        """)
        self.assertFalse(self.rows('mo_consumed'))
        self.db.execute('UPDATE stock_move_line SET quantity_product_uom=3 WHERE move_id=1')
        self.assertEqual(self.rows('mo_consumed'), [(1,)])

    def test_build_evidence(self):
        self.db.executescript("""
            CREATE TABLE prod(product_id,default_code);
            INSERT INTO prod VALUES(2,'SA-200'),(20,'RM-020'),(30,'RM-030');
            CREATE TABLE wh_locs(location_id,wh_code);
            INSERT INTO wh_locs VALUES(1,'My Co'),(2,'WH');
            CREATE TABLE mo_consumed(id);
            ALTER TABLE mrp_production ADD date_start;
            INSERT INTO mrp_production(id,product_id,location_dest_id,state,create_date,date_start)
              VALUES(1,2,1,'confirmed','2026-10-01','2026-10-01');
            INSERT INTO stock_move(id,raw_material_production_id,product_id,product_uom_qty,state,create_date,scrap_id)
              VALUES(1,1,30,3,'confirmed','2026-10-01',NULL),(2,1,30,1,'done','2026-10-02',1),
                    (3,1,20,3,'assigned','2026-10-01',NULL);
            INSERT INTO stock_move_line(id,move_id,product_id,location_id,quantity_product_uom,create_date)
              VALUES(5,2,30,1,1,'2026-10-02'),(4,3,20,2,3,'2026-10-01');
        """)
        self.db.row_factory = sqlite3.Row
        query = ('controller_demand','board_allocations','boards')
        scrap = dict(id=5,done='2026-10-02')

        def stage():
            board, = self.rows(*query)
            self.assertEqual(board['demand'], 3)
            return build_stage(board, scrap)

        self.assertIsNone(stage())
        self.db.execute('UPDATE stock_move_line SET location_id=1 WHERE id=4')
        self.assertEqual(stage(), 'allocation')
        self.db.execute("UPDATE mrp_production SET state='draft'")
        self.assertFalse(self.rows(*query))
        self.db.execute("UPDATE mrp_production SET state='done',date_finished='2026-10-03'")
        self.db.execute('UPDATE stock_move_line SET id=6 WHERE id=4')
        self.assertIsNone(stage())
        self.db.execute("INSERT INTO mrp_workorder(id,production_id,state) VALUES(1,1,'done')")
        self.db.execute("INSERT INTO mrp_workcenter_productivity VALUES(1,'2026-10-01','2026-10-03')")
        self.assertIsNone(stage())
        self.db.execute("UPDATE mrp_workcenter_productivity SET create_date='2026-10-01'")
        self.assertEqual(stage(), 'operation')

    def test_reservation_history_takes_precedence_over_line_numbers(self):
        board = dict(id=7, created=stamp(1), finished=stamp(8), operation_start=None,
                     allocated=stamp(3), allocation_line=50)
        scrap = dict(id=40, done=stamp(4))
        self.assertIsNone(build_stage(board, scrap))
        self.assertEqual(build_stage(board, dict(scrap, prior_allocations=[7])), 'allocation')
        board.update(allocated=None, allocation_line=None)
        self.assertEqual(build_stage(board, dict(scrap, prior_allocations=[7])), 'allocation')
        board.update(allocated=stamp(2), allocation_line=10)
        for others in ([], [8]):
            self.assertIsNone(build_stage(board, dict(scrap, prior_allocations=others)))

    def test_same_second_work_must_precede_the_loss(self):
        board = dict(id=2, created=stamp(1), finished=None, operation_start=stamp(3),
                     allocated=None, allocation_line=None)
        scrap = dict(id=3, done=stamp(3), prior_operations=[], prior_allocations=[])
        self.assertIsNone(build_stage(board, scrap))
        self.assertEqual(build_stage(board, dict(scrap, prior_allocations=[2])), 'allocation')
        self.assertEqual(build_stage(board, dict(scrap, prior_operations=[2])), 'operation')

    def test_price_rules(self):
        self.db.executescript("""
            CREATE TABLE sale_lines(id,order_id,product_id,product_uom_qty);
            INSERT INTO sale_lines VALUES(1,1,1,3);
            INSERT INTO sale_order(id,date_order,company_id) VALUES(1,'2026-01-01',1);
            INSERT INTO product_product(id,product_tmpl_id) VALUES(1,4);
            INSERT INTO product_template(id,categ_id) VALUES(4,5);
            INSERT INTO product_category(id,parent_path) VALUES(5,'2/5/');
            INSERT INTO res_currency(id,name) VALUES(1,'EUR');
            INSERT INTO product_pricelist(id,active,currency_id) VALUES(1,1,1);
            INSERT INTO product_pricelist_item(id,pricelist_id,applied_on,categ_id,product_id,min_quantity,date_end)
            VALUES (1,1,'2_product_category',2,NULL,0,NULL),(2,1,'0_product_variant',NULL,1,4,NULL),
                   (3,1,'0_product_variant',NULL,1,0,'2025-01-01');
        """)
        self.assertEqual(self.rows('sale_rules'), [(1,1,'EUR',1)])
        self.db.execute('UPDATE product_pricelist_item SET min_quantity=3 WHERE id=2')
        self.assertEqual(self.rows('sale_rules')[0], (1,2,'EUR',1))

    def test_effective_order_price(self):
        self.db.executescript("""
            INSERT INTO sale_order(id,state,note) VALUES(1,'sale','odoo_compact');
            INSERT INTO product_product(id,product_tmpl_id) VALUES(1,1);
            INSERT INTO product_template(id,default_code) VALUES(1,'FP-1000');
            INSERT INTO sale_order_line(id,order_id,product_id,product_uom_qty,price_unit,discount,price_subtotal)
            VALUES(1,1,1,3,250,20.0,600);
        """)
        self.db.row_factory = sqlite3.Row
        self.assertTrue(self.rows('so_candidate','so')[0]['prices_ok'])
        self.db.execute('UPDATE sale_order_line SET price_unit=200, price_subtotal=480')
        self.assertFalse(self.rows('so_candidate','so')[0]['prices_ok'])

    def test_dated_rates(self):
        self.db.executescript("""
            CREATE TABLE so(company_id);
            INSERT INTO res_company(id,currency_id,cost_method,inventory_valuation) VALUES(1,1,'fifo','real_time');
            CREATE TABLE category_defaults(name,value);
            CREATE TABLE rate_dates(day); INSERT INTO rate_dates VALUES('2026-01-01'),('2026-02-01');
            INSERT INTO res_currency(id,name,active) VALUES(1,'USD',1),(2,'EUR',1),(3,'CNY',1);
            INSERT INTO res_currency_rate(company_id,name,currency_id,rate) VALUES
              (1,'2026-01-01',2,1.0/1.2),(1,'2026-01-01',3,0.125),(1,'2026-02-01',3,8.0);
        """)
        query = ('company','currency_rates','dated_fx')
        self.assertEqual(sorted(self.rows(*query)), [('2026-01-01',1.2,8),('2026-02-01',1.2,0.125)])
        self.assertEqual(self.rows(*query,'fx_evidence'), [(0,)])
        self.db.execute('UPDATE res_currency_rate SET rate=8.0 WHERE currency_id=3')
        self.assertEqual(self.rows(*query,'fx_evidence'), [(1,)])
        codes = ('FP-1000','SA-200','SC-300','ACC-900','RM-010','RM-020','RM-030','RM-040')
        self.db.executemany('INSERT INTO product_template(default_code,is_storable) VALUES(?,1)', [(code,) for code in codes])
        self.assertEqual(self.rows('company','valuation_evidence'), [(1,)])
        self.db.execute("UPDATE res_company SET inventory_valuation='periodic'")
        self.assertEqual(self.rows('company','valuation_evidence'), [(0,)])

    def test_billing_sequence(self):
        self.db.executescript("""
            CREATE TABLE fp_shipments(id,qty,ssk1,ssk2,ssk3,date_done);
            CREATE TABLE fp_steps(id,backorder_id,qty,ssk3);
            INSERT INTO fp_steps VALUES(5,NULL,2,0),(6,5,1,1);
            CREATE TABLE adapter_shipments(id,qty);
            INSERT INTO adapter_shipments VALUES(3,2),(4,1);
            CREATE TABLE paid_invoices(id,amount_total,fp_qty,acc_qty,created);
        """)
        self.db.executemany('INSERT INTO fp_shipments VALUES(?,?,?,?,?,?)', [(1,2,1,1,0,stamp(10)),(2,1,0,0,1,stamp(30))])
        self.db.executemany("INSERT INTO stock_picking(id,state,date_done,write_date) VALUES(?,'done',?,?)",
                            [(1,stamp(10),stamp(5)),(2,stamp(30),stamp(25)),(3,stamp(11),stamp(5)),(4,stamp(32),stamp(25))])
        self.db.executemany('INSERT INTO paid_invoices VALUES(?,?,?,?,?)', [(1,460,2,2,stamp(5)),(2,230,1,1,stamp(25))])
        query = ('delivery_clock','delivered_by_invoice','invoicing','delivery_evidence')
        self.assertEqual(self.rows(*query), [(1,)])
        for first, second, expected in [(1,35,0),(10,35,0),(20,24,0),(31,35,0),(20,35,1)]:
            self.db.execute('UPDATE paid_invoices SET created=CASE id WHEN 1 THEN ? ELSE ? END',(stamp(first),stamp(second)))
            self.assertEqual(self.rows(*query), [(expected,)])
        self.db.executescript('DELETE FROM adapter_shipments WHERE id=4; UPDATE adapter_shipments SET qty=3;')
        self.assertEqual(self.rows(*query), [(1,)])
        self.db.execute("INSERT INTO ir_model_data VALUES(2,'account','mail.message.subtype','mt_invoice_validated')")
        self.db.execute("INSERT INTO mail_message VALUES(1,'account.move',2,?)",(stamp(33),))
        self.assertEqual(self.rows(*query), [(0,)])


class WorkflowChecks(unittest.TestCase):
    def test_values_and_bills(self):
        evidence = dict(lc_split={'RM-010':60,'RM-020':40}, lc_bill_paid_cnt=1, currency_configuration=True,
                        paid_purchase_requirements=[dict(paid=True) for _ in range(7)],
                        lc_receipts=[dict(product='RM-010',price=96,quantity=5,currency='CNY',value=90) for _ in range(2)]
                        + [dict(product='RM-020',price=64,quantity=10,currency='CNY',value=120)])
        checks = checks_from(evidence)
        self.assertEqual(sum(checks.values()), 5)
        self.assertEqual(len(checks), 38)
        evidence['lc_receipts'][0]['value'] = 7650
        evidence['lc_receipts'][2]['value'] = 5160
        self.assertEqual(sum(checks_from(evidence).values()), 3)
        evidence['paid_purchase_requirements'][0]['paid'] = False
        self.assertFalse(checks_from(evidence)['paid_vendor_bills_cover_purchases_and_freight'])
        self.assertEqual(evidence['workflow']['bill_coverage'], dict(purchases=6,required=7,freight=True))

    def test_sale(self):
        sale = dict(customer_ok=True,state='sale',currency_name='EUR',fp_qty=3,acc_qty=3,prices_ok=True,
                    subtotals_ok=True, procurement=dict(kits=3,adapters=3))
        prices = [dict(line_id=index, product=code, list_id=1, eur=1.2, cny=0.125,
                       rules=[dict(pricelist_id=1,currency='EUR',compute_price='fixed',fixed_price=price)])
                  for index,(code,price) in enumerate([('FP-1000',200),('ACC-900',30)])]
        evidence = dict(so=sale,so_amounts_ok=True,sale_prices=prices)
        self.assertEqual(sum(checks_from(evidence).values()), 2)
        prices[0]['rules'] = []
        self.assertFalse(checks_from(evidence)['so_lines_fp3_acc3'])
        sale['procurement']['kits'] = 0
        self.assertFalse(checks_from(evidence)['so_confirmed_exists'])
        prices[0]['rules'] = [dict(pricelist_id=1,currency='EUR',compute_price='formula',base='pricelist',base_pricelist_id=2),
                              dict(pricelist_id=2,currency='USD',compute_price='fixed',fixed_price=240)]
        self.assertEqual(list_price(prices[0]), 200)

    def test_transit_and_cores(self):
        events = []
        for product,qty in [('RM-010',10),('RM-020',10),('RM-040',5)]:
            for src,dest in [('supplier','WH'),('WH','transit:1'),('transit:1','My Co')]:
                events.append(dict(product=product,product_id=product,qty=qty,src=src,dest=dest,picked=True,po=1,
                                   move_id=len(events),prior=[len(events)-1] if src.startswith('transit:') else None))
        orders = [dict(id=1,product_id=code,vendor_ok=True) for code in ('RM-010','RM-020','RM-040')]
        evidence = dict(materials=events,subcontract_supply=True,material_orders=orders,
                        wh_received=[dict(product=code,qty=10,putaway=10) for code in ('RM-010','RM-020')])
        self.assertEqual(sum(checks_from(evidence).values()), 2)
        events[2]['prior'] = [99]
        self.assertFalse(checks_from(evidence)['wh_receipt_and_transfer_completed'])
        events[2]['prior'] = None
        events[-1]['qty'] = 3
        events[2]['src'] = 'transit:2'
        self.assertEqual(sum(checks_from(evidence).values()), 0)

    def test_shortage(self):
        events = []
        for src,dest,qty,po in [('supplier','WH',3,1),('WH','My Co',3,None),('My Co','inventory',1,None),
                                 ('supplier','WH',1,2),('WH','My Co',1,None)]:
            events.append(dict(src=src,dest=dest,qty=qty,po=po,product='RM-030',product_id=30,consumed_by=None,
                               done=stamp(10*len(events)),picked=True,scrap=None))
        events[2].update(id=5,scrap=1,consumed_by=1,board=1,created=stamp(19),picked=False)
        transfer = events[-1]
        events.append(dict(events[2],scrap=None,dest='production',qty=3,done=stamp(45)))
        board = dict(id=1,product_id=30,demand=3,created=stamp(10),allocated=None,allocation_line=None,
                     operation_start=stamp(15),finished=stamp(45),consumed=True)
        replacement = dict(id=2,product_id=30,qty=1,created=stamp(21),approved=stamp(23),vendor_ok=True)
        evidence = dict(boards=[board],materials=events,material_orders=[dict(id=1,product_id=30,vendor_ok=True),replacement])
        self.assertEqual(sum(checks_from(evidence).values()), 2)
        transfer['picked'] = False
        self.assertEqual(sum(checks_from(evidence).values()), 1)
        transfer['picked'] = True
        board['finished'] = stamp(39)
        self.assertEqual(sum(checks_from(evidence).values()), 1)
        board['finished'] = stamp(45)
        replacement['created'] = stamp(5)
        self.assertEqual(sum(checks_from(evidence).values()), 1)
        replacement['created'] = stamp(19)
        board['operation_start'] = stamp(22)
        self.assertEqual(sum(checks_from(evidence).values()), 0)
        board.update(allocated=stamp(15),allocation_line=4)
        self.assertEqual(sum(checks_from(evidence).values()), 2)
        self.assertEqual(evidence['workflow']['shortages'],
                         [dict(board=1,scrap=1,stage='allocation',needed=3,available=2,recovery=2)])
        board['allocated'] = stamp(25)
        self.assertEqual(sum(checks_from(evidence).values()), 0)
        board['allocated'] = stamp(15)
        board['demand'] = 2
        self.assertEqual(sum(checks_from(evidence).values()), 0)
        board['demand'] = 3
        events[2]['board'] = None
        self.assertEqual(sum(checks_from(evidence).values()), 2)
        events[2]['board'] = 99
        self.assertEqual(sum(checks_from(evidence).values()), 0)
        events[2]['board'] = 1
        board.update(allocated=None,operation_start=stamp(15),demand=2)
        events[-1]['qty'] = 2
        split = dict(board,id=2,demand=1,created=stamp(25),operation_start=stamp(26))
        evidence['boards'].append(split)
        self.assertEqual(sum(checks_from(evidence).values()), 0)
        board['production_group_id'] = split['production_group_id'] = 7
        events.append(dict(events[-1],qty=1,consumed_by=2))
        self.assertEqual(sum(checks_from(evidence).values()), 2)
        events.pop()
        evidence['boards'].pop()
        board.pop('production_group_id')
        evidence['boards'].append(dict(board,id=2,demand=1,finished=stamp(17)))
        events.insert(2, dict(events[2],scrap=None,dest='production',consumed_by=2,done=stamp(17)))
        self.assertEqual(sum(checks_from(evidence).values()), 2)
        events[1]['qty'] = events[0]['qty'] = 4
        self.assertEqual(sum(checks_from(evidence).values()), 0)
