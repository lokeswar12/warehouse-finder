-- 00_bootstrap_test.sql
-- Run once as the postgres admin user. Creates a scratch copy of the
-- database for automated tests. Same owner, schema and access as wh_finder.
-- Users crm_owner and crm_app already exist (created by 00_bootstrap.sql).

CREATE DATABASE wh_finder_test
  OWNER crm_owner
  ENCODING 'UTF8'
  TEMPLATE template0;

REVOKE ALL ON DATABASE wh_finder_test FROM PUBLIC;
GRANT CONNECT ON DATABASE wh_finder_test TO crm_app;

\connect wh_finder_test

REVOKE ALL ON SCHEMA public FROM PUBLIC;
CREATE SCHEMA app AUTHORIZATION crm_owner;
GRANT USAGE ON SCHEMA app TO crm_app;
