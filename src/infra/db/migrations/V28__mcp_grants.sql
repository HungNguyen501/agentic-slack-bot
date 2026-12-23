-- Which bot may use an MCP connection and who of its users (RFC-012), the record of each use, and the cached access token of a
-- client_credentials connection (the token itself is in Vault, as the secret is).

alter table public.mcp_connections
    add column if not exists token_secret_id uuid,
    add column if not exists token_expires_at timestamp with time zone;

create table if not exists public.mcp_grants (
    connection_id uuid not null references public.mcp_connections (id) on delete cascade,
    bot_id text not null references public.bots (id) on delete cascade,
    audience text not null default 'admins' check (audience in ('admins', 'channels')),
    channel_ids text[] not null default '{}',
    granted_by text not null,
    created_at timestamp with time zone not null default now(),
    updated_at timestamp with time zone not null default now(),
    primary key (connection_id, bot_id),
    check (audience = 'admins' or cardinality(channel_ids) > 0)
);

drop trigger if exists mcp_grants_set_updated_at on public.mcp_grants;
create trigger mcp_grants_set_updated_at
before update on public.mcp_grants
for each row execute function public._set_updated_at();

create table if not exists public.mcp_audit_log (
    id bigint generated always as identity primary key,
    bot_id text not null,
    connection_name text not null,
    user_id text not null,
    channel text not null,
    thread_ts text not null,
    tool text not null,
    outcome text not null,
    created_at timestamp with time zone not null default now()
);

alter table public.mcp_grants enable row level security;
alter table public.mcp_audit_log enable row level security;
revoke all privileges on table public.mcp_grants, public.mcp_audit_log from anon, authenticated;
