-- Grants are made by an operator (`make mcp-grant`), not from Slack, so a connection has no owner bot any more: which bots may use it
-- is mcp_grants alone (RFC-012).

alter table public.mcp_connections drop column if exists owner_bot_id;
