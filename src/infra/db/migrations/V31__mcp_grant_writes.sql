-- Writing is opt-in per grant (`make mcp-grant MCP_WRITE=1`), on top of the connection's scopes, so a grant made for reading stays
-- read-only (RFC-012). `target` is the issue an audited call was about, such as ENG-123, when it could be told.

alter table public.mcp_grants add column if not exists can_write boolean not null default false;

alter table public.mcp_audit_log add column if not exists target text not null default '';
