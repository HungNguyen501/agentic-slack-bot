-- The workspace's service principals the bot knows, as a pointer: enough to find one by its Databricks id instead of listing every principal,
-- and to know whether credentials were stored for it. It holds no credential, encrypted or not: the secret goes to the Databricks secret
-- scope `service-principal-credentials` (RFC-011) and nowhere else. Databricks stays the authority on whether a principal exists and is active.
--
-- `credentials_expire_time` is when the secret last stored in the scope expires (null: none stored yet, so the next approval stores one).
-- The old `service_principal_secrets` table is dropped by a later migration, once no running image reads it.

create table if not exists public.service_principals (
    email text primary key,
    display_name text not null,
    client_id text not null,
    databricks_id text not null,
    active boolean not null default true,
    credentials_expire_time timestamp with time zone,
    created_at timestamp with time zone not null default now(),
    updated_at timestamp with time zone not null default now()
);

drop trigger if exists service_principals_set_updated_at on public.service_principals;
create trigger service_principals_set_updated_at
before update on public.service_principals
for each row execute function public._set_updated_at();
