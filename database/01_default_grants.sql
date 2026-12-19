-- 01_default_grants.sql
-- Run once as crm_owner, BEFORE the first migration.
-- Every table/sequence crm_owner creates in schema "app" automatically
-- lets crm_app read and write rows (but not alter or drop the table).

ALTER DEFAULT PRIVILEGES FOR ROLE crm_owner IN SCHEMA app
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO crm_app;

ALTER DEFAULT PRIVILEGES FOR ROLE crm_owner IN SCHEMA app
  GRANT USAGE, SELECT ON SEQUENCES TO crm_app;
