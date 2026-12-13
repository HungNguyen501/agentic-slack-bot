-- The data-platform repository settings an approval used (repo, base branch and the two file paths, read from the `data-platform-repo` skill),
-- so a cancel can refuse when the skill names something else now instead of reading the wrong branch or file.
-- null for every request approved before this migration: a cancel then has nothing to compare and applies no check.

alter table public.access_requests
    add column if not exists repo_settings jsonb;
