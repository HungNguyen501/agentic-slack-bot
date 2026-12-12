-- Moves the per-bot values that still have a column of their own into the `settings` document (RFC-009, PRD-008): the skills a bot may
-- use (`enabled_skills`, now the list `settings.skills`), its admins (`settings.admin_users`) and its Slack app (`settings.app_id`).
--
-- This is the "expand" step. The three old columns stay, because the previous image selects them, but they become generated columns
-- computed from `settings`: the previous image reads correct values, they can never disagree with the document, and a write to one is
-- refused, so a revocation made in the old place can't be silently lost. V22 (its own pull request) drops them once no running image
-- reads them, then the helper function: the columns depend on it.
--
-- Deploy order: apply this migration BEFORE rolling out the image that reads the new keys. From here on, change these values in
-- `settings` only (merge with `||` or `jsonb_set`; replacing the whole document erases them).
--
-- The migration stops, changing nothing, when:
--   * a bot has a non-empty enabled_skills: every bot is given every skill below, which would widen it (PRD-008 Q1);
--   * there are bots but agent_skills is empty: they would be given no skill. (A database with no bots yet, such as a fresh one, has nothing
--     to give and passes: its agent_skills is filled by the sync that runs after Flyway.)
--   * two active bots share an app id, or a value cannot be stored in the document.

-- Immutable, so a generated column may use it; a subquery is not allowed in one. A value that is not a list reads as empty, so that the
-- checks below, not this function, are what refuse it.
create or replace function public._bots_settings_text_array(document jsonb) returns text[] language sql immutable as $$
    select case when jsonb_typeof(document) = 'array' then array(select jsonb_array_elements_text(document)) else '{}'::text[] end
$$;

do $$
begin
    if exists (select 1 from public.bots where cardinality(enabled_skills) > 0) then
        raise exception 'V21: a bot has a non-empty enabled_skills; decide what it gets (PRD-008 Q1)';
    end if;
    if exists (select 1 from public.bots) and not exists (select 1 from public.agent_skills) then
        raise exception 'V21: bots exist but agent_skills is empty; run make skills-sync first (PRD-008 FR-6)';
    end if;
end
$$;

-- skills: every skill, in file order (the always-loaded ones are inert in the list). admin_users is written for every bot so that "no
-- admins" is visible in the row; app_id only when there is one.
update public.bots
set settings = settings || jsonb_strip_nulls(jsonb_build_object(
    'skills', (select to_jsonb(array_agg(name order by filename)) from public.agent_skills),
    'admin_users', to_jsonb(admin_users),
    'app_id', nullif(app_id, '')
));

alter table public.bots
add constraint bots_settings_skills_valid check (
    settings -> 'skills' is null
    or (jsonb_typeof(settings -> 'skills') = 'array' and not jsonb_path_exists(settings, 'strict $.skills[*] ? (@.type() != "string")'))
),
add constraint bots_settings_admin_users_valid check (
    settings -> 'admin_users' is null
    or (jsonb_typeof(settings -> 'admin_users') = 'array' and not jsonb_path_exists(settings, 'strict $.admin_users[*] ? (@.type() != "string")'))
),
add constraint bots_settings_app_id_valid check (
    settings -> 'app_id' is null or (jsonb_typeof(settings -> 'app_id') = 'string' and settings ->> 'app_id' <> '')
);

-- The copy must equal what the columns hold before they are replaced (PRD-008 NFR-5).
do $$
begin
    if exists (
        select 1 from public.bots
        where admin_users is distinct from public._bots_settings_text_array(settings -> 'admin_users')
           or nullif(app_id, '') is distinct from settings ->> 'app_id'
    ) then
        raise exception 'V21: the copy into settings differs from the old columns';
    end if;
end
$$;

alter table public.bots drop column enabled_skills, drop column admin_users, drop column app_id;

-- enabled_skills as the previous image reads it: the list in settings. That image reads an empty list as "all skills", while an empty or
-- absent settings.skills means no routed skill, so that case is shown as a one-name list no skill has: the previous image then routes
-- nothing too, and a rolling deploy or a rollback never widens a bot.
alter table public.bots
add column enabled_skills text[] generated always as (
    case when jsonb_typeof(settings -> 'skills') = 'array' and jsonb_array_length(settings -> 'skills') > 0
        then public._bots_settings_text_array(settings -> 'skills') else array['(none)'] end
) stored,
add column admin_users text[] generated always as (public._bots_settings_text_array(settings -> 'admin_users')) stored,
add column app_id text generated always as (settings ->> 'app_id') stored;

-- Serves the receiver's lookup by app id, and refuses two active bots with one Slack app (before, the first match won, arbitrarily).
create unique index bots_active_app_id_key on public.bots ((settings ->> 'app_id')) where active;
