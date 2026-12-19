-- 00_bootstrap.sql
-- Run once as the postgres admin user. Creates users, database and schema.
-- Passwords are NOT set here; they are set interactively afterwards.

CREATE ROLE crm_owner LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
CREATE ROLE crm_app   LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;

CREATE DATABASE wh_finder
  OWNER crm_owner
  ENCODING 'UTF8'
  TEMPLATE template0;

-- Only crm_app (and the owner) may connect
REVOKE ALL ON DATABASE wh_finder FROM PUBLIC;
GRANT CONNECT ON DATABASE wh_finder TO crm_app;

\connect wh_finder

-- Nobody may create objects in the shared default schema
REVOKE ALL ON SCHEMA public FROM PUBLIC;

-- Our own schema, owned by crm_owner; crm_app may only use it
CREATE SCHEMA app AUTHORIZATION crm_owner;
GRANT USAGE ON SCHEMA app TO crm_app;
