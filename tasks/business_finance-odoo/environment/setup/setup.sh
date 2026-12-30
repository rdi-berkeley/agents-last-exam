#!/usr/bin/env bash
# PostgreSQL and Odoo start with the machine (supervisord). Wait until Odoo serves odoo_compact's
# login page and answers XML-RPC, so the agent starts with working services, and fail setup when
# it never does.
set -euo pipefail
python3 - <<'PY'
import sys, time, urllib.request, xmlrpc.client
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
deadline = time.time() + 300
while time.time() < deadline:
    try:
        with opener.open("http://localhost:8069/web/login", timeout=30) as response:
            if response.status == 200:
                common = xmlrpc.client.ServerProxy("http://localhost:8069/xmlrpc/2/common")
                if common.authenticate("odoo_compact", "admin@example.com", "admin", {}) == 2:
                    sys.exit(0)
    except (OSError, xmlrpc.client.Error):
        pass
    time.sleep(2)
sys.exit("Odoo did not serve odoo_compact on http://localhost:8069 within 300 s")
PY

# Install the workflow journal after Odoo has initialized the schema.
runuser -u postgres -- psql -X -q -v ON_ERROR_STOP=1 -d odoo_compact <<'SQL'
-- A move line can disappear when Odoo releases and reassigns stock. Record the
-- positive allocations, work starts and scrap movements in one sequence.
-- Rollbacks leave no evidence. No grade or target product is stored here.
BEGIN;
CREATE TABLE public.stock_allocation_history (
    event_no bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    board_id integer, move_id integer, line_id integer NOT NULL,
    product_id integer, source_id integer, scrap_id integer, workorder_id integer
);
REVOKE ALL ON public.stock_allocation_history FROM PUBLIC, odoo;
GRANT INSERT (board_id, move_id, line_id, product_id, source_id, scrap_id, workorder_id)
    ON public.stock_allocation_history TO odoo;
CREATE FUNCTION public.record_component_event() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path = pg_catalog AS $$
BEGIN
    INSERT INTO public.stock_allocation_history
        (board_id, move_id, line_id, product_id, source_id, scrap_id)
    SELECT m.raw_material_production_id, m.id, NEW.id, NEW.product_id, NEW.location_id, m.scrap_id
    FROM public.stock_move m
    WHERE m.id = NEW.move_id AND m.product_id = NEW.product_id
      AND (m.scrap_id IS NOT NULL OR
           (m.raw_material_production_id IS NOT NULL AND m.state NOT IN ('draft','cancel','done')));
    RETURN NULL;
END;
$$;
REVOKE ALL ON FUNCTION public.record_component_event() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.record_component_event() TO odoo;
CREATE TRIGGER record_component_event
AFTER INSERT OR UPDATE OF quantity_product_uom, move_id, location_id, product_id ON public.stock_move_line
FOR EACH ROW WHEN (NEW.quantity_product_uom > 0)
EXECUTE FUNCTION public.record_component_event();
CREATE FUNCTION public.record_work_start() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path = pg_catalog AS $$
BEGIN
    INSERT INTO public.stock_allocation_history (board_id, workorder_id, line_id)
    SELECT wo.production_id, wo.id, NEW.id
    FROM public.mrp_workorder wo WHERE wo.id = NEW.workorder_id AND wo.state <> 'cancel';
    RETURN NULL;
END;
$$;
REVOKE ALL ON FUNCTION public.record_work_start() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.record_work_start() TO odoo;
CREATE TRIGGER record_work_start
AFTER INSERT OR UPDATE OF date_start, workorder_id ON public.mrp_workcenter_productivity
FOR EACH ROW WHEN (NEW.date_start IS NOT NULL AND NEW.workorder_id IS NOT NULL)
EXECUTE FUNCTION public.record_work_start();
COMMIT;
SQL
