-- What a bot posts while the agent works, and whether it is animated. An admin changes both by asking the bot
-- (the update_thinking_animation tool). The default of thinking_emoji is BotsConfigs.DEFAULT_THINKING_EMOJI
-- (src/bots/core/configs.py), and the check mirrors BotsConfigs.THINKING_EMOJI_RE: keep them in step. A row edited by hand
-- must still be a shortcode, or the placeholder of every reply would fail to post.
--
-- Deploy order: apply this migration BEFORE rolling out the image that reads the columns. Every bot lookup (receiver,
-- worker, scheduler) selects them, so the new code against an unmigrated database fails each request. The old code
-- ignores the columns, so migrating first is safe.

alter table public.bots
add column if not exists thinking_emoji text not null default ':pepe-pray:'
    check (thinking_emoji ~ '^:[a-z0-9_+''-]{1,40}:$'),
add column if not exists thinking_enabled boolean not null default true;
