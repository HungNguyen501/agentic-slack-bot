-- One JSON document for everything an admin can set on a bot (RFC-008), so the next setting is a key and not a column. It holds one
-- object per feature, e.g. {"thinking": {"emoji": ":eyes:", "enabled": false}}; a key that is absent means the default, so '{}' is a
-- bot nobody configured and the defaults live only in code (BotsConfigs in src/bots/core/configs.py).
--
-- This is the "expand" step: it copies the two V18 columns (thinking_emoji, thinking_enabled) into the document and leaves them in
-- place, so the previous image keeps working. A later migration (V20, its own pull request) drops them once no running image reads
-- them. A change an admin makes through the previous image after this migration goes to the old columns and is not copied again.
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
