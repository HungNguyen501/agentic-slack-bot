-- The data-platform repository settings an approval used (repo, base branch and the two file paths, read from the `data-platform-repo` skill),
-- so a cancel can refuse when the skill names something else now instead of reading the wrong branch or file.
--
-- Requests approved before the settings were read from the skill used the values that were fixed in the code then; they are written here, so
-- a cancel of those compares against what they really used. (A change of the skill that differs from them makes such a cancel refuse.)
-- Requests that are not approved have no settings yet: an approval records them.

alter table public.access_requests
    add column if not exists repo_settings jsonb;

update public.access_requests
set repo_settings = jsonb_build_object(
    'name', 'vireox-data-platform',
    'base_branch', 'main',
    'rules_path', 'core/platform/configs/prod/access_control/rules_v2.yaml',
    'service_principals_path', 'core/platform/configs/prod/access_control/service_principals.yaml'
)
where status = 'approved' and repo_settings is null;
