-- The changes of a thread are looked up on every request that is offered Linear tools, and the audit log only grows.
create index if not exists mcp_audit_log_thread on public.mcp_audit_log (bot_id, channel, thread_ts);
