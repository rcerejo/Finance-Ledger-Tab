\set ON_ERROR_STOP on
\getenv migrator_password FINANCE_MIGRATOR_PASSWORD
\getenv runtime_password FINANCE_RUNTIME_PASSWORD
\getenv dbt_password FINANCE_DBT_PASSWORD

CREATE ROLE finance_migrator LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOINHERIT NOBYPASSRLS PASSWORD :'migrator_password';
CREATE ROLE finance_runtime LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOINHERIT NOBYPASSRLS PASSWORD :'runtime_password';
CREATE ROLE finance_dbt LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOINHERIT NOBYPASSRLS PASSWORD :'dbt_password';

CREATE DATABASE finance OWNER finance_migrator;
CREATE DATABASE finance_test OWNER finance_migrator;
REVOKE ALL ON DATABASE postgres, template1, finance, finance_test FROM PUBLIC;
GRANT CONNECT ON DATABASE finance TO finance_runtime, finance_dbt;
GRANT CONNECT ON DATABASE finance_test TO finance_runtime;

\connect finance
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO finance_runtime, finance_dbt;
CREATE SCHEMA finance_analytics AUTHORIZATION finance_dbt;
GRANT USAGE ON SCHEMA finance_analytics TO finance_runtime;

\connect finance_test
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO finance_runtime;
