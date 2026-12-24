-- `secret_version` counts the secrets a connection has had, so an access token obtained with a replaced secret is not cached after the
-- replacement. `detail` holds what a grant or revoke changed, for the audit record of it.

alter table public.mcp_connections add column if not exists secret_version integer not null default 1;

alter table public.mcp_audit_log add column if not exists detail text not null default '';
