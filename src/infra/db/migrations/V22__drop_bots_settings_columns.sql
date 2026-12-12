-- Contract step of RFC-009: skills, admins and the Slack app of a bot live in `bots.settings` (V21), so the three compatibility columns
-- go: `enabled_skills`, `admin_users` and `app_id`, which V21 turned into generated columns for the previous image to read.
--
-- Deploy order: merge this only after the image that reads `settings` runs in every environment, production included, and has done so
-- for a working day. The previous image selects the three columns, so once they are gone every bot lookup of that image fails. After
-- this migration the image can't go back to the previous code without a new migration that adds plain columns and copies the values out
-- of `settings`; the values themselves are not lost.
--
-- The columns go first: they are computed by the helper function, which can't be dropped while they exist. The unique index on the
-- active app id and the checks on `settings` stay.

alter table public.bots
drop column if exists enabled_skills,
drop column if exists admin_users,
drop column if exists app_id;

drop function if exists public._bots_settings_text_array(jsonb);
