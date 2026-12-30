#!/usr/bin/env bash
# Build-time smoke test, run as the agent account with a scratch HOME (see smoke_services.sh).
set -euo pipefail
for tool in odoo odoo-bin psql pg_dump pg_restore createdb python python3 pip firefox wkhtmltopdf curl jq; do
  command -v "$tool"
done
version=$(odoo --version); echo "$version"; echo "$version" | grep -qx 'Odoo Server 19.0-20260528'
version=$(psql --version); echo "$version"; echo "$version" | grep -q 'psql (PostgreSQL) 16.16'

# The database: odoo signs in by password and is no superuser; postgres is out of reach.
export PGPASSWORD=odoo
psql -X -h localhost -U odoo -d odoo_compact -Atc "SELECT rolsuper, rolcreaterole FROM pg_roles WHERE rolname = current_user" | grep -qx 'f|f'
test "$(psql -X -h localhost -U odoo -d odoo_compact -Atc "SELECT pg_catalog.pg_get_userbyid(datdba) FROM pg_database WHERE datname = 'odoo_compact'")" = odoo
unset PGPASSWORD
for host in /var/run/postgresql localhost; do
  if psql -X -w -h "$host" -U postgres -d postgres -c 'SELECT 1' > /dev/null 2>&1; then
    echo "the agent reached the postgres superuser through $host"; exit 1
  fi
done

# Odoo over XML-RPC: version, login, the start state.
python - <<'PY'
import xmlrpc.client
url = "http://localhost:8069"
common = xmlrpc.client.ServerProxy(f"{url}/xmlrpc/2/common")
print("server", common.version()["server_version"])
uid = common.authenticate("odoo_compact", "admin@example.com", "admin", {})
assert uid == 2, uid
models = xmlrpc.client.ServerProxy(f"{url}/xmlrpc/2/object")
call = lambda model, method, *args, **kw: models.execute_kw("odoo_compact", uid, "admin", model, method, list(args), kw)
companies = call("res.company", "search_read", [], fields=["name", "currency_id"])
assert len(companies) == 1 and companies[0]["currency_id"][1] == "USD", companies
whs = call("stock.warehouse", "search_read", [], fields=["code", "company_id", "reception_steps", "delivery_steps"])
assert sorted(w["code"] for w in whs) == ["My Co", "WH"] and len({w["company_id"][0] for w in whs}) == 1, whs
need = {"sale_management", "purchase_stock", "sale_mrp", "mrp_subcontracting_purchase", "mrp_subcontracting_dropshipping",
        "stock_landed_costs", "hr_expense", "l10n_us", "stock_account", "mrp_account", "stock_dropshipping"}
got = {m["name"] for m in call("ir.module.module", "search_read", [["state", "=", "installed"]], fields=["name"])}
assert need <= got, need - got
assert not call("ir.module.module", "search_count", [["demo", "=", True]]), "demo data"
for model in ("sale.order", "purchase.order", "mrp.production", "account.move", "stock.picking", "res.currency.rate", "mrp.bom"):
    assert call(model, "search_count", []) == 0, model
codes = ["FP-1000", "SA-200", "SC-300", "RM-010", "RM-020", "RM-030", "RM-040", "ACC-900", "FREIGHT-100"]
assert not call("product.product", "search_count", [["default_code", "in", codes]])
assert not call("res.partner", "search_count", [["ref", "!=", False]])
print("XML-RPC: start state", whs)
PY

# odoo shell on the service's configuration (ODOO_RC), as this account.
test "$ODOO_RC" = /etc/odoo/odoo.conf
out=$(printf '%s\n' "print('SHELL', sorted(env['stock.warehouse'].search([]).mapped('code')))" \
    | odoo shell -d odoo_compact --no-http 2>&1)
echo "$out" | grep -q "SHELL \['My Co', 'WH'\]" || { echo "$out"; exit 1; }
for tool in ss netstat; do command -v "$tool"; done

# The one Python: odoo, its libraries and the standard layer together; reportlab draws a barcode.
python - <<'PY'
import odoo, odoo.release, psycopg2, lxml, werkzeug, reportlab, numpy, pandas, matplotlib, scipy, openpyxl, PIL
import geoip2.database, rlPyCairo
from reportlab.graphics.barcode import createBarcodeDrawing
assert createBarcodeDrawing("Code128", value="WH/IN/00001", width=600, height=100).asString("png")[:4] == b"\x89PNG"
print("python imports: odoo", odoo.release.version, "psycopg2", psycopg2.__version__, "pandas", pandas.__version__)
PY

# The web client: sign in through the login form and load the backend, as a browser does.
jar=$HOME/cookies
csrf=$(curl -fs -c "$jar" -b "$jar" http://localhost:8069/web/login | grep -o 'name="csrf_token" value="[^"]*"' | head -1 | sed 's/.*value="//; s/"$//')
test "$(curl -s -c "$jar" -b "$jar" -o /dev/null -w '%{http_code} %{redirect_url}' \
    --data-urlencode "csrf_token=$csrf" --data-urlencode login=admin@example.com --data-urlencode password=admin \
    http://localhost:8069/web/login)" = "303 http://localhost:8069/odoo"
test "$(curl -s -c "$jar" -b "$jar" -o "$HOME/odoo.html" -w '%{http_code}' http://localhost:8069/odoo)" = 200
grep -q 'odoo.__session_info__\|web.assets_web' "$HOME/odoo.html"
echo "web client: signed in, backend 200"

# Firefox renders the login page; wkhtmltopdf renders a PDF.
mkdir -p "$HOME/ff"
timeout 180 firefox --headless --no-remote --profile "$HOME/ff" --window-size 1280,900 \
    --screenshot "$HOME/login.png" http://localhost:8069/web/login > "$HOME/ff.log" 2>&1 \
    || { cat "$HOME/ff.log"; exit 1; }
python - "$HOME/login.png" <<'PY'
import sys
from PIL import Image
image = Image.open(sys.argv[1])
assert image.size == (1280, 900), image.size
assert len(set(image.convert("L").getdata())) > 10, "blank page"
print("Firefox screenshot", image.size)
PY
echo '<h1>smoke</h1>' > "$HOME/p.html"
wkhtmltopdf -q "$HOME/p.html" "$HOME/p.pdf"
head -c 4 "$HOME/p.pdf" | grep -q '%PDF'
echo "smoke test passed"
