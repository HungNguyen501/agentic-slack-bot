-- The song and the artist a character followed were only metadata: nothing read them to choose or render a voice. The
-- characters are now defined by their name, sender name, bindings, persona and voices alone.
--
-- Deploy order: roll out the image that no longer selects these columns BEFORE this migration reaches a database (CI migrates
-- on merge to master, ahead of the image). Until the new image is running, the old code's character reads fail and, as for any
-- unreadable table, every reminder and reply falls back to the default voice; nothing else breaks. The dropped data is not
-- kept anywhere but the seed files in git history.

alter table public.characters
drop column if exists song,
drop column if exists artist;
