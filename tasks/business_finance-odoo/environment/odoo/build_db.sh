#!/usr/bin/env bash
# Build-time creation of the start database, run as root (see the Dockerfile): the odoo role,
# then odoo_compact through Odoo itself, without demo data. Attachments are kept in the database
# (ir_attachment.location = db) before the apps are installed, so the odoo command works for
# any account that reads /etc/odoo/odoo.conf, not only for the service's.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
as_odoo() { runuser -u odoo -- env HOME=/var/lib/odoo LANG=C.UTF-8 "$@"; }
pg_ctlcluster 16 main start
runuser -u postgres -- psql -X -q -v ON_ERROR_STOP=1 -d postgres \
    -c "CREATE ROLE odoo LOGIN PASSWORD 'odoo' CREATEDB NOSUPERUSER NOCREATEROLE NOREPLICATION NOBYPASSRLS"
cd /var/lib/odoo
as_odoo odoo -c /etc/odoo/odoo.conf -d odoo_compact -i base --without-demo --stop-after-init --no-http
as_odoo odoo shell -c /etc/odoo/odoo.conf -d odoo_compact --no-http < "$here/attachments_in_db.py"
as_odoo odoo -c /etc/odoo/odoo.conf -d odoo_compact --without-demo --stop-after-init --no-http \
    -i sale_management,purchase_stock,sale_mrp,mrp_subcontracting_purchase,mrp_subcontracting_dropshipping,stock_landed_costs,hr_expense,l10n_us
as_odoo odoo shell -c /etc/odoo/odoo.conf -d odoo_compact --no-http < "$here/start_state.py"
pg_ctlcluster 16 main stop
