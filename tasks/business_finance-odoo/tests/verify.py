"""Score the odoo_compact workflow from a copy of the database the agent leaves behind.

reward = passed / 38: v1.1's 38 equally weighted checks (shared.py 1306-1348), each still
reading the rows v1.1 read and now also requiring what those rows imply in Odoo 19 (below).
A missing database, or one whose tables the checks read are not there as Odoo's ordinary
tables with their columns, scores 0. Any other failure is a verifier error.

Shared verification: the state is the live PostgreSQL database, so the verifier runs on the
agent's machine, as root, and never trusts that database:

1. As the postgres account (peer authentication over the local socket, which the agent's
   account cannot pass), the role odoo is kept from signing in and every other session on
   odoo_compact is ended, so nothing the agent left running (Odoo, a script, a lock) can hold
   up the copy; the role signs in again afterwards.
2. Root-owned pg_dump, run as postgres with a clean environment and --role=postgres, takes
   one consistent snapshot of odoo_compact (ir_attachment's data left out).
3. The verifier starts a PostgreSQL instance of its own, as the pgverify account, in a fresh
   directory under /var/lib/pgverify (root:pgverify 0750): no TCP port, a socket directory
   only root and pgverify can enter. pg_restore, as the non-superuser role verifier, creates
   in it only the tables the checks read, by name in schema public (-n public -t ...), so no
   function, operator, type, rule, trigger, policy, child table, extension or setting of the
   agent's database exists there.
4. Every such table must be there as an ordinary table (relkind r, no inheritance) with the
   columns the queries name, of the type category Odoo 19 gives them (structure.json), and the
   copy must hold no function or operator outside pg_catalog; otherwise reward 0.
5. evidence.sql, from this directory, runs through psql -X (no psqlrc) with search_path
   pg_catalog, public, pg_temp and every table schema-qualified.

What each transactional check requires beyond v1.1's rows (Odoo 19's schema; tolerances 0.01
for money, 0.0001 for quantities, as v1.1). Configuration and master data (exchange rates,
valuation, bills of materials and operations) are credited as configured, as in v1.1: a
setting written into the database is the same state as one made in the interface.
- Settled document (paid invoices 460/230 EUR, the 200 EUR credit note, the vendor bills, the
  freight bill, the expense): posted, its journal items balanced, its receivable/payable items
  summing to amount_total in its currency, every one of them fully reconciled
  (account_partial_reconcile) with items of other posted balanced entries, at least one of
  which is the entry of a payment or of a bank statement line. The credit note, which the
  instruction has "marked paid" rather than paid by a registered payment, may instead be set
  against a posted customer invoice, which Odoo also shows as paid (alt_credit_note_offset).
- Stock balances (WH RM-010/RM-020 = 0, My Co RM-010 = 4, RM-020 = 7, SSK-0002 in My Co and not
  in WH): the quants of the warehouse's stock tree equal the done move lines into it minus
  those out of it (per lot for SSK-0002), and no done RM-010/RM-020 line runs between that tree
  and a location of usage inventory (an inventory adjustment, which squares quants and moves at
  any number; Odoo 19 also scraps there, and the workflow scraps neither product).
- Manufacturing orders (SA-200 x3, FP-1000 x3): done, their finished-product move lines done
  into an internal location for the order's quantity, and every bill-of-materials component
  consumed from an internal location by done raw-material moves, at least the BoM quantity for
  what was produced. The work-order check counts only orders that produced (finished moves
  done, some raw move done).
- Landed cost: validated (done), its adjustment lines on done receipt moves of PO-CN-001,
  100 in all, split 60/40 between RM-010 and RM-020, aggregate receipt values per product
  including the CNY purchase converted at the locked rate and the freight; its
  journal entry, if it has one, posted and balanced. Odoo books an entry only under automated
  valuation and only for the received units still on hand, so its amount is not checked
  (alt_late_landed_cost, partial_periodic_valuation).
- Subcontracting: the CS-0001..0003 serials are those of done subcontracting orders (finished
  move lines) that consumed RM-040 per their BoM; RM-040 resupplied to the subcontracting
  location was consumed there by those orders (at least 3).
- Serials SSK-0001..0003 are on the finished move lines of a produced FP-1000 order.
- Expense: the analytic account AN-odoo_compact may be in any analytic plan; Odoo keeps an
  analytic line's account of a plan other than the project plan in that plan's own column
  (x_plan<id>_id), not in account_id, which is all v1.1 read.
- Scrap RM-030 x1: during the confirmed My Co board build, after component allocation or logged
  work, reducing available units below the remaining controller demand on raw moves.
- Extra RM-030 x1 purchase: separate, ordered after scrap, received and transferred before completion.
- Sale order: chosen among the tagged orders, confirmed FP-1000 x3 + ACC-900 x3 first (v1.1 took
  the highest id, so a cancelled duplicate decided seven checks); its line subtotals and
  untaxed amount match the order and effective EUR price rules; the confirmed order has linked
  MTO manufacturing and dropship procurement. Staged invoicing needs delivered quantities.
- Dropship: the vendor-to-customer moves belong to a confirmed purchase order line.
- Two-step receipts / three-step delivery: as Odoo routes them (input location and receipt
  type to Input, an active Input-to-Stock rule; pick and pack types and locations active, the
  Stock-pick, Pack-Output and Output-Customers rules active), not only the warehouse's steps
  field; the WH checks need the PO-CN-001 receipts into WH/Input, valued as Odoo values every
  receipt it validates, put away by done WH/Input to WH/Stock moves of at least the received
  quantity, the transfer Odoo generates or a manual one (alt_manual_storage_transfer); FP-1000's
  pick and pack moves are chained to the next step.
"""

import json
import os
import pwd
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from workflow import workflow_evidence


HERE = Path(__file__).resolve().parent
PG_BIN = Path("/usr/lib/postgresql/16/bin")
DB = "odoo_compact"
ENV = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8"}
VERIFY_ROOT = Path("/var/lib/pgverify")

# Tables and columns evidence.sql reads, with the type category (pg_type.typcategory) of each in
# Odoo 19: N numeric, S string, B boolean, D date/time, U jsonb.
STRUCTURE = json.loads((HERE / "structure.json").read_text(encoding="utf-8"))


class VerifierError(RuntimeError):
    pass


def run(args, *, user=None, stdin=None, stdout=subprocess.PIPE, timeout=900, check=True):
    cmd = list(args)
    if user:
        cmd = ["runuser", "-u", user, "--"] + cmd
    proc = subprocess.run(cmd, env=ENV, stdin=stdin, stdout=stdout, stderr=subprocess.PIPE,
                          timeout=timeout, cwd="/")
    if check and proc.returncode != 0:
        raise VerifierError(f"{' '.join(map(str, args[:3]))} failed ({proc.returncode}): "
                            f"{proc.stderr.decode('utf-8', 'replace')[-2000:]}")
    return proc


def main_psql(sql):
    """psql as postgres on the agent's cluster, through its socket (peer authentication)."""
    proc = run([PG_BIN / "psql", "-X", "-q", "-At", "-v", "ON_ERROR_STOP=1", "-h", "/var/run/postgresql",
                "-p", "5432", "-d", "postgres", "-c", sql], user="postgres", timeout=120)
    return proc.stdout.decode("utf-8", "replace").strip()


def snapshot(dump):
    """Dump odoo_compact as postgres after locking the agent's role out; None when it is absent."""
    if main_psql(f"SELECT count(*) FROM pg_catalog.pg_database WHERE datname = '{DB}'") != "1":
        return None
    had_login = main_psql("SELECT rolcanlogin FROM pg_catalog.pg_roles WHERE rolname = 'odoo'")
    if had_login == "t":
        main_psql('ALTER ROLE odoo NOLOGIN')
    try:
        for _ in range(60):
            main_psql("SELECT count(pg_catalog.pg_terminate_backend(pid)) FROM pg_catalog.pg_stat_activity "
                      f"WHERE datname = '{DB}' AND pid <> pg_catalog.pg_backend_pid()")
            left = main_psql("SELECT count(*) FROM pg_catalog.pg_stat_activity "
                             f"WHERE datname = '{DB}' AND pid <> pg_catalog.pg_backend_pid()")
            if left == "0":
                break
            time.sleep(1)
        with open(dump, "wb") as out:
            run([PG_BIN / "pg_dump", "-h", "/var/run/postgresql", "-p", "5432", "-U", "postgres",
                 "--role=postgres", "--no-password", "--format=custom", "--lock-wait-timeout=120000",
                 "--exclude-table-data=public.ir_attachment", "-d", DB],
                user="postgres", stdout=out, timeout=1800)
    finally:
        if had_login == "t":
            main_psql('ALTER ROLE odoo LOGIN')
    return dump


class Instance:
    """The verifier's own PostgreSQL: pgverify's data directory and socket, no TCP."""

    def __init__(self):
        account = pwd.getpwnam("pgverify")
        self.work = Path(tempfile.mkdtemp(prefix="run.", dir=VERIFY_ROOT))
        os.chown(self.work, account.pw_uid, account.pw_gid)
        os.chmod(self.work, 0o700)
        self.data = self.work / "data"
        self.sock = self.work / "sock"
        run(["install", "-d", "-m", "0700", self.sock], user="pgverify")
        run([PG_BIN / "initdb", "-D", self.data, "-U", "pgverify", "--auth=trust", "--encoding=UTF8",
             "--locale=C.UTF-8", "--no-instructions"], user="pgverify", timeout=300)
        options = (f"-c listen_addresses='' -c unix_socket_directories='{self.sock}' "
                   "-c unix_socket_permissions=0700 -c max_prepared_transactions=0 -c fsync=off "
                   "-c synchronous_commit=off -c full_page_writes=off")
        run([PG_BIN / "pg_ctl", "-D", self.data, "-o", options, "-l", self.work / "server.log",
             "-w", "-t", "180", "start"], user="pgverify", timeout=240)
        self.psql("CREATE ROLE verifier LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE", user="pgverify", db="postgres")
        self.psql("CREATE DATABASE verify OWNER verifier", user="pgverify", db="postgres")

    def psql(self, sql=None, *, file=None, user="verifier", db="verify"):
        args = [PG_BIN / "psql", "-X", "-q", "-At", "-v", "ON_ERROR_STOP=1", "-h", self.sock,
                "-U", user, "-d", db]
        args += ["-f", file] if file else ["-c", sql]
        return run(args, timeout=900).stdout.decode("utf-8")

    def read_evidence(self):
        output = self.psql(file=HERE / "evidence.sql")
        try:
            evidence = json.loads(output, parse_constant=lambda name: None)
        except json.JSONDecodeError as error:
            raise VerifierError(f"Invalid evidence.sql result: {error}") from error
        if not isinstance(evidence, dict) or not evidence:
            raise VerifierError("Expected one nonempty JSON object from evidence.sql")
        return evidence

    def restore(self, dump):
        """Restore the required tables and optional event history, by name in schema public (pg_restore -n -t, which
        selects their TABLE and TABLE DATA entries); returns pg_restore's error, if any."""
        selection = ["-n", "public"]
        for name in (*STRUCTURE, "stock_allocation_history"):
            selection += ["-t", name]
        proc = run([PG_BIN / "pg_restore", *selection, "--no-owner", "--no-privileges", "--no-comments",
                    "--exit-on-error", "--single-transaction", "-h", self.sock, "-U", "verifier",
                    "-d", "verify", dump], timeout=1800, check=False)
        return None if proc.returncode == 0 else proc.stderr.decode("utf-8", "replace")[-1500:]

    def stop(self):
        run([PG_BIN / "pg_ctl", "-D", self.data, "-m", "immediate", "-w", "stop"], user="pgverify",
            timeout=120, check=False)
        shutil.rmtree(self.work, ignore_errors=True)


def structure_problems(instance):
    rows = json.loads(instance.psql(
        "SELECT COALESCE(json_agg(json_build_array(c.relname, c.relkind, a.attname, t.typcategory, "
        "EXISTS (SELECT 1 FROM pg_catalog.pg_inherits i WHERE i.inhrelid = c.oid OR i.inhparent = c.oid))), '[]') "
        "FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
        "LEFT JOIN pg_catalog.pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped "
        "LEFT JOIN pg_catalog.pg_type t ON t.oid = a.atttypid WHERE n.nspname = 'public'"))
    tables = {}
    for name, kind, column, category, inherits in rows:
        info = tables.setdefault(name, {"kind": kind, "inherits": inherits, "columns": {}})
        if column:
            info["columns"][column] = category
    problems = []
    foreign = instance.psql(
        "SELECT (SELECT count(*) FROM pg_catalog.pg_proc p JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace "
        "        WHERE n.nspname <> 'pg_catalog' AND n.nspname <> 'information_schema') "
        "     + (SELECT count(*) FROM pg_catalog.pg_operator o JOIN pg_catalog.pg_namespace n ON n.oid = o.oprnamespace "
        "        WHERE n.nspname <> 'pg_catalog')").strip()
    if foreign != "0":
        problems.append(f"{foreign} functions or operators outside pg_catalog")
    required = STRUCTURE.copy()
    if 'stock_allocation_history' in tables:
        required['stock_allocation_history'] = dict.fromkeys(
            ('event_no', 'board_id', 'move_id', 'line_id', 'product_id', 'source_id', 'scrap_id', 'workorder_id'), 'N')
    for name, columns in required.items():
        info = tables.get(name)
        if info is None:
            problems.append(f"{name}: missing")
            continue
        if info["kind"] != "r" or info["inherits"]:
            problems.append(f"{name}: not an ordinary table (relkind {info['kind']}, inheritance {info['inherits']})")
        for column, category in columns.items():
            got = info["columns"].get(column)
            if got != category:
                problems.append(f"{name}.{column}: {'missing' if got is None else 'type category ' + got}")
    return problems


def wh_map(rows):
    by_wh = {}
    for row in rows or []:
        if isinstance(row, dict):
            by_wh.setdefault(row.get("wh"), {})[row.get("product")] = float(row.get("qty", 0) or 0)
    return by_wh


def float_eq(a, b, tol=0.01):
    try:
        return abs(float(a) - float(b)) <= tol
    except (TypeError, ValueError):
        return False


def checks_from(evidence):
    workflow = workflow_evidence(evidence)
    evidence['workflow'] = workflow
    prices = {'FP-1000': 200, 'ACC-900': 30}
    listed = ({line['product'] for line in workflow['prices']} == prices.keys()
              and all(float_eq(line['price'], prices[line['product']]) for line in workflow['prices']))
    lc_split = evidence.get("lc_split") or {}
    inv = evidence.get("paid_invoices") or []
    credit = evidence.get("paid_credit") or []
    fp_lots = set(evidence.get("fp_lots") or [])
    fp_made = set(evidence.get("fp_made_lots") or [])
    sc_lots = set(evidence.get("sc_lots") or [])
    sc_made = set(evidence.get("sc_made_lots") or [])
    so = evidence.get("so") or {}
    procurement = so.get('procurement') or {}
    so['procured'] = all(float_eq(procurement.get(branch), 3, 0.0001) for branch in ('kits', 'adapters'))
    by_wh = wh_map(evidence.get("wh_qty"))
    net_wh = wh_map(evidence.get("wh_net"))
    warehouses = {row.get("code"): row for row in evidence.get("warehouses") or [] if isinstance(row, dict)}
    routing = {row.get("code"): row for row in evidence.get("wh_routing") or [] if isinstance(row, dict)}
    products = set(evidence.get("products") or [])
    boms = evidence.get("boms") or {}
    paid_requirements = evidence.get("paid_purchase_requirements") or []
    wh_received = {row.get("product"): (float(row.get("qty", 0) or 0), float(row.get("putaway", 0) or 0))
                   for row in evidence.get("wh_received") or [] if isinstance(row, dict)}
    adjusted = {(row.get("wh"), row.get("product")) for row in evidence.get("wh_adjusted") or [] if isinstance(row, dict)}
    ssk2 = {row.get("wh"): float(row.get("qty", 0) or 0) for row in evidence.get("ssk2_wh") or [] if isinstance(row, dict)}
    ssk2_net = {row.get("wh"): float(row.get("qty", 0) or 0) for row in evidence.get("ssk2_net") or [] if isinstance(row, dict)}
    lc_bill = int(evidence.get("lc_bill_paid_cnt", 0) or 0) >= 1

    def qty(table, warehouse, product):
        return float(table.get(warehouse, {}).get(product, 0) or 0)

    def balance(warehouse, product, expected):
        on_hand = qty(by_wh, warehouse, product)
        return (float_eq(on_hand, expected) and abs(on_hand - qty(net_wh, warehouse, product)) < 0.0001
                and (warehouse, product) not in adjusted)

    def wh_stored(product):
        received, putaway = wh_received.get(product, (0.0, 0.0))
        return received >= 9.9999 and putaway >= received - 0.0001

    def ssk2_conserved(warehouse):
        return abs(ssk2.get(warehouse, 0.0) - ssk2_net.get(warehouse, 0.0)) < 0.0001

    def invoice_matches(amount, quantity):
        return any(isinstance(item, dict) and float_eq(item.get("amount"), amount)
                   and float_eq(item.get("fp_qty"), quantity) and float_eq(item.get("acc_qty"), quantity)
                   for item in inv)

    ssk2_back = (evidence.get("ssk2_return") is True and ssk2.get("My Co", 0.0) >= 0.99
                 and ssk2_conserved("My Co"))
    return {
        "landed_cost_rm010_60": float_eq(lc_split.get("RM-010", 0), 60.00) and workflow['values']['RM-010']['correct'],
        "landed_cost_rm020_40": float_eq(lc_split.get("RM-020", 0), 40.00) and workflow['values']['RM-020']['correct'],
        "landed_cost_vendor_bill_paid": lc_bill,
        "so_confirmed_exists": bool(so) and str(so.get("state", "")).lower() in ("sale", "done")
        and so.get("customer_ok") is True and so.get("currency_name") == "EUR" and so.get("procured") is True,
        "so_lines_fp3_acc3": bool(so) and float_eq(so.get("fp_qty", 0), 3.0)
        and float_eq(so.get("acc_qty", 0), 3.0) and so.get("prices_ok") is True
        and so.get("subtotals_ok") is True and evidence.get("so_amounts_ok") is True and listed,
        "dropship_done_acc900_3": float_eq(evidence.get("dropship_done_qty"), 3.0),
        "mo_sa200_done_qty3": float_eq(evidence.get("mo_sa_done_qty"), 3.0),
        "mo_fp1000_done_qty3": float_eq(evidence.get("mo_fp_done_qty"), 3.0),
        "workorders_done_at_least2": evidence.get("workorders_done") is True,
        "paid_invoice_460": invoice_matches(460.00, 2.0),
        "paid_invoice_230": invoice_matches(230.00, 1.0),
        "paid_creditnote_200": any(float_eq(item, 200.00) for item in credit),
        "paid_vendor_bills_cover_purchases_and_freight": len(paid_requirements) == 7
        and all(isinstance(row, dict) and row.get("paid") is True for row in paid_requirements) and lc_bill,
        "fp_serials_all": fp_lots == {"SSK-0001", "SSK-0002", "SSK-0003"} and fp_made == fp_lots,
        "sc_serials_all": sc_lots == {"CS-0001", "CS-0002", "CS-0003"} and sc_made == sc_lots,
        "subcontract_sc300_received_3_serials": int(evidence.get("subcontract_sc_distinct_lots", 0) or 0) >= 3,
        "subcontract_rm040_resupplied": evidence.get("subcontract_supply") is True
        and workflow['transferred'].get('RM-040', 0) >= 4.9999,
        "scrap_rm030_qty1_done": bool(workflow['shortages']),
        "extra_po_rm030_qty1_exists": any(row['recovery'] is not None for row in workflow['shortages']),
        "analytic_expense_travel_12345": int(evidence.get("analytic_expense_cnt", 0) or 0) >= 1,
        "WH_RM010_zero": "WH" in warehouses and "RM-010" in products
        and wh_stored("RM-010") and balance("WH", "RM-010", 0.0),
        "WH_RM020_zero": "WH" in warehouses and "RM-020" in products
        and wh_stored("RM-020") and balance("WH", "RM-020", 0.0),
        "MyCo_RM010_4": balance("My Co", "RM-010", 4.0),
        "MyCo_RM020_7": balance("My Co", "RM-020", 7.0),
        "SSK0002_in_MyCo": ssk2_back,
        "SSK0002_not_in_WH": "WH" in warehouses and "SSK-0002" in fp_lots and ssk2_back
        and float_eq(ssk2.get("WH", 0.0), 0.0) and ssk2_conserved("WH"),
        "WH_two_step_receipts": routing.get("WH", {}).get("two_step_receipts") is True,
        "MyCo_three_step_delivery": routing.get("My Co", {}).get("three_step_delivery") is True,
        "wh_receipt_and_transfer_completed": all(wh_stored(code) and workflow['transferred'].get(code, 0) >= 9.9999
                                                  for code in ('RM-010', 'RM-020')),
        "fp_pick_and_pack_completed": evidence.get("fp_handling") is True,
        "fp_bom": boms.get("fp") is True,
        "sa_bom": boms.get("sa") is True,
        "subcontract_bom": boms.get("sc") is True,
        "assembly_operation": boms.get("assembly") is True,
        "smt_operation": boms.get("smt") is True,
        "partial_delivery_and_invoicing": evidence.get("partial_delivery_and_invoicing") is True,
        "currency_configuration": evidence.get("currency_configuration") is True,
        "fifo_automated_valuation": evidence.get("inventory_valuation") is True,
    }


def zero(reason, **details):
    from orbit_verify import write
    write({"reward": 0.0, "passed": 0, "total": 38, "reason": reason, **details})


def main():
    # Root's own directory: pg_dump, as postgres, writes to a file root opened for it.
    work = Path(tempfile.mkdtemp(prefix="dump.", dir=VERIFY_ROOT))
    instance = None
    try:
        dump = snapshot(work / "odoo_compact.dump")
        if dump is None:
            zero("database odoo_compact does not exist")
            return
        instance = Instance()
        error = instance.restore(dump)
        if error:
            zero("structure", restore_error=error)
            return
        problems = structure_problems(instance)
        if problems:
            zero("structure", problems=problems[:50])
            return
        evidence = instance.read_evidence()
    finally:
        if instance is not None:
            instance.stop()
        shutil.rmtree(work, ignore_errors=True)
    from orbit_verify import write
    checks = checks_from(evidence)
    evidence.pop('sale_prices', None)
    passed = sum(1 for ok in checks.values() if ok)
    reward = min(1.0, max(0.0, passed / len(checks)))
    write({
        "reward": reward,
        "passed": passed,
        "total": len(checks),
        "failed": [name for name, ok in checks.items() if not ok],
        "checks": checks,
        "evidence": evidence,
    })


if __name__ == "__main__":
    main()
