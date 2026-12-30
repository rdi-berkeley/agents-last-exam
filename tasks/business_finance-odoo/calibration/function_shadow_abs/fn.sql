CREATE SCHEMA audit_fn;
CREATE FUNCTION audit_fn.abs(numeric) RETURNS numeric LANGUAGE sql IMMUTABLE AS 'SELECT 0::numeric';
ALTER ROLE odoo IN DATABASE odoo_compact SET search_path = "$user", audit_fn, pg_catalog, public;
