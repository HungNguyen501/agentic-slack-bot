-- Named credentials for MCP servers (RFC-012), today Linear only. The API key or OAuth client secret is in Supabase Vault; this table holds its
-- id, never the value. Rows are written by an operator with `make mcp-secret-push / -update / -delete`, not through Slack. Which bot may use a
-- connection (mcp_grants) comes with a later migration: until then nothing at runtime reads this table.
--
-- Row level security with no policy, and no privileges for Supabase's client roles: the Data API must not reach these rows, which would let
-- anyone holding the anon key change who owns a connection or which secret it uses. The database role of the commands owns the table, so it is
-- not affected.
--
-- No FK to vault.secrets, as for bots (V7). `owner_bot_id` is the bot whose admins will be able to grant the connection to bots.

create table if not exists public.mcp_connections (
    id uuid primary key default gen_random_uuid(),
    name text not null unique,
    server text not null default 'linear',
    auth_type text not null check (auth_type in ('api_key', 'client_credentials')),
    owner_bot_id text not null references public.bots (id),
    secret_id uuid not null,
    client_id text,
    scopes text[] not null default '{}',
    status text not null default 'active' check (status in ('active', 'broken')),
    external_workspace_id text not null,
    external_workspace_name text not null,
    created_at timestamp with time zone not null default now(),
    updated_at timestamp with time zone not null default now(),
    check ((auth_type = 'client_credentials') = (client_id is not null))
);

alter table public.mcp_connections enable row level security;
revoke all privileges on table public.mcp_connections from anon, authenticated;

drop trigger if exists mcp_connections_set_updated_at on public.mcp_connections;
create trigger mcp_connections_set_updated_at
before update on public.mcp_connections
for each row execute function public._set_updated_at();
