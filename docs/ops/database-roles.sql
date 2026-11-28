-- LexFlow database roles (run once per environment as the database owner/admin).
--
-- Why: Postgres row-level security (see backend/app/db/rls.py) is SKIPPED for
-- superusers and BYPASSRLS roles. Run migrations with the owner role, but connect
-- the API, workers and beat with an ordinary application role so tenant isolation
-- has database-level defense in depth.
--
-- Replace <strong-password> and lexflow_db with your values.

CREATE ROLE lexflow_app LOGIN PASSWORD '<strong-password>' NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE;

GRANT CONNECT ON DATABASE lexflow_db TO lexflow_app;
GRANT USAGE ON SCHEMA public TO lexflow_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO lexflow_app;
GRANT USAGE, SELECT, UPDATE ON ALL SEQUENCES IN SCHEMA public TO lexflow_app;

-- Tables/sequences created by future migrations (run as the owner role):
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO lexflow_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT, UPDATE ON SEQUENCES TO lexflow_app;

-- Audit logs are append-only for the application.
REVOKE UPDATE, DELETE ON audit_logs FROM lexflow_app;

-- Statement timeout for the app role (needed when DB_PGBOUNCER=true):
ALTER ROLE lexflow_app SET statement_timeout = '60s';

-- Then:  DATABASE_URL  (api/worker/beat) -> lexflow_app
--        migrate job                     -> owner role
