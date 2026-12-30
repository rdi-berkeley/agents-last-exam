"""Run one workflow script through Odoo's ORM on odoo_compact, with the service's configuration
(/etc/odoo/odoo.conf, readable by the agent), and commit it; the script sees env, Command and fields.

The Odoo service keeps a cron thread, whose transaction can win a row the script updates
(psycopg2 SerializationFailure, "could not serialize access due to concurrent update"). Odoo's own
RPC layer reruns a request then; a script that does not commit part way is rerun here the same way,
on a fresh cursor, up to four times."""
import sys
import time
import traceback
import warnings

warnings.filterwarnings("ignore")
import odoo
from odoo import Command, SUPERUSER_ID, api, fields
from psycopg2.errors import DeadlockDetected, SerializationFailure

odoo.tools.config.parse_config(["-c", "/etc/odoo/odoo.conf", "-d", "odoo_compact",
                                "--max-cron-threads=0", "--log-level=error", "--no-http"])
registry = odoo.modules.registry.Registry("odoo_compact")
with open(sys.argv[1], encoding="utf-8") as source:
    code = source.read()
retries = 0 if "cr.commit()" in code else 4
for attempt in range(retries + 1):
    with registry.cursor() as cr:
        env = api.Environment(cr, SUPERUSER_ID, {})
        namespace = {"env": env, "Command": Command, "fields": fields, "__file__": sys.argv[1]}
        try:
            exec(compile(code, sys.argv[1], "exec"), namespace)
            cr.commit()
            print("COMMITTED", sys.argv[1], flush=True)
            break
        except (SerializationFailure, DeadlockDetected):
            cr.rollback()
            if attempt == retries:
                traceback.print_exc()
                sys.exit(1)
            print("RETRY", attempt + 1, "after a concurrent update", sys.argv[1], flush=True)
        except Exception:
            cr.rollback()
            traceback.print_exc()
            sys.exit(1)
    time.sleep(5)
