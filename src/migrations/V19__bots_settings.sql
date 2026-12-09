-- One JSON document for everything an admin can set on a bot (RFC-008), so the next setting is a key and not a column. It holds one
-- object per feature, e.g. {"thinking": {"emoji": ":eyes:", "enabled": false}}; a key that is absent means the default, so '{}' is a
-- bot nobody configured and the defaults live only in code (BotsConfigs in src/bots/core/configs.py).
--
-- This is the "expand" step: it copies the two V18 columns (thinking_emoji, thinking_enabled) into the document and leaves them in
-- place, so the previous image keeps working. A trigger (at the end) keeps the two representations in step until then, so a change an
-- admin makes through either image, or after rolling back, is seen by the other. A later migration (V20, its own pull request) drops
-- the trigger, its function and the old columns once no running image reads them, in that order: the function names the columns.
--
-- Deploy order: apply this migration BEFORE rolling out the image that reads `settings`. Every bot lookup (receiver, worker, scheduler)
-- selects it, so the new code against an unmigrated database fails each request.
--
-- The checks keep a row edited by hand usable: the emoji pattern mirrors BotsConfigs.THINKING_EMOJI_RE (keep them in step), and the
-- operators ? and ?| are avoided because a JDBC-based tool can read ? as a parameter marker.

alter table public.bots
add column if not exists settings jsonb not null default '{}'::jsonb;

-- A bot still at the defaults stays '{}'; everything else carries over. V18's check already makes every stored emoji a valid name.
update public.bots
set settings = jsonb_build_object('thinking', jsonb_build_object('emoji', thinking_emoji, 'enabled', thinking_enabled))
where thinking_emoji <> ':pepe-pray:' or thinking_enabled is not true;

alter table public.bots
add constraint bots_settings_is_object check (jsonb_typeof(settings) = 'object'),
add constraint bots_settings_thinking_valid check (
    settings -> 'thinking' is null
    or (
        jsonb_typeof(settings -> 'thinking') = 'object'
        and (
            settings #> '{thinking,emoji}' is null
            or (jsonb_typeof(settings #> '{thinking,emoji}') = 'string' and settings #>> '{thinking,emoji}' ~ '^:[a-z0-9_+''-]{1,40}:$')
        )
        and (settings #> '{thinking,enabled}' is null or jsonb_typeof(settings #> '{thinking,enabled}') = 'boolean')
    )
);

-- Keeps bots.settings and the V18 columns in step while both are read. The previous image writes only the columns and the new one only
-- settings, so whichever side a statement changed is copied to the other. When a statement changes both, settings wins. The checks above
-- run after this trigger, so a value of the wrong type is skipped here (the default) and then refused by the check. The defaults repeat
-- BotsConfigs.DEFAULT_THINKING_EMOJI and the V18 column defaults, and go away with the trigger.
create or replace function public._bots_sync_thinking_columns() returns trigger language plpgsql as $$
begin
    if tg_op = 'UPDATE' and new.settings is not distinct from old.settings then
        if new.thinking_emoji is distinct from old.thinking_emoji or new.thinking_enabled is distinct from old.thinking_enabled then
            new.settings := jsonb_set(
                new.settings, '{thinking}',
                coalesce(new.settings -> 'thinking', '{}'::jsonb) || jsonb_build_object('emoji', new.thinking_emoji, 'enabled', new.thinking_enabled),
                true
            );
        end if;
    elsif tg_op = 'INSERT' and new.settings = '{}'::jsonb and (new.thinking_emoji <> ':pepe-pray:' or new.thinking_enabled is not true) then
        new.settings := jsonb_build_object('thinking', jsonb_build_object('emoji', new.thinking_emoji, 'enabled', new.thinking_enabled));
    else
        new.thinking_emoji := case
            when jsonb_typeof(new.settings #> '{thinking,emoji}') = 'string' then new.settings #>> '{thinking,emoji}'
            else ':pepe-pray:'
        end;
        new.thinking_enabled := case
            when jsonb_typeof(new.settings #> '{thinking,enabled}') = 'boolean' then (new.settings #>> '{thinking,enabled}')::boolean
            else true
        end;
    end if;
    return new;
end
$$;

create trigger bots_sync_thinking_columns
before insert or update on public.bots
for each row execute function public._bots_sync_thinking_columns();
