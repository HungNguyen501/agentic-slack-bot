-- Contract step of RFC-008: the thinking animation lives in bots.settings (V19), so the two V18 columns, and the trigger that kept them in
-- step with it, go. V18's check on thinking_emoji goes with its column.
--
-- Deploy order: merge this only after the image that reads `settings` runs in every environment. The previous image selects both columns,
-- so once they are gone every bot lookup of that image fails. After this migration a rollback to that image needs a new migration that
-- adds the columns back and copies the values out of `settings`; the values themselves are not lost.
--
-- The order matters: the trigger function names the columns, so the trigger and the function go first.

drop trigger if exists bots_sync_thinking_columns on public.bots;
drop function if exists public._bots_sync_thinking_columns();

alter table public.bots
drop column if exists thinking_emoji,
drop column if exists thinking_enabled;
