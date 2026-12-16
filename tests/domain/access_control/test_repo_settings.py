import pytest

from domain.access_control.errors import RepoSettingsError
from domain.access_control.repo_settings import DataPlatformRepo, parse_repo_settings
from domain.skills.source import parse_skill_file

BLOCK = """\
repo: vireox-data-platform
base_branch: main
rules_path: core/rules.yaml
service_principals_path: core/principals.yaml
"""


def body(block: str = BLOCK) -> str:
    return f"# Settings\n\nProse that is not read.\n\n```config\n{block}```\n\nMore prose.\n"


def test_parse_reads_the_four_settings_from_the_config_block():
    assert parse_repo_settings(body()) == DataPlatformRepo("vireox-data-platform", "main", "core/rules.yaml", "core/principals.yaml")


def test_parse_skips_blank_lines_and_comments_and_trims_values():
    block = "# the repo\n\nrepo:   vireox-data-platform  \nbase_branch: release/2027\nrules_path: a/b.yaml\n  # indented comment\nservice_principals_path: a/c.yaml\n"

    repo = parse_repo_settings(body(block))

    assert (repo.name, repo.base_branch) == ("vireox-data-platform", "release/2027")


def test_parse_reads_only_the_first_config_block():
    text = body() + "\n```config\nrepo: other\n```\n"

    assert parse_repo_settings(text).name == "vireox-data-platform"


def test_parse_refuses_text_without_a_config_block():
    with pytest.raises(RepoSettingsError, match="no ```config block"):
        parse_repo_settings("# Settings\n\n```yaml\nrepo: x\n```\n")


@pytest.mark.parametrize("key", ["repo", "base_branch", "rules_path", "service_principals_path"])
def test_parse_refuses_a_block_that_lacks_a_key(key):
    block = "".join(line + "\n" for line in BLOCK.splitlines() if not line.startswith(f"{key}:"))

    with pytest.raises(RepoSettingsError, match=f"no `{key}`"):
        parse_repo_settings(body(block))


def test_parse_refuses_a_key_with_an_empty_value():
    with pytest.raises(RepoSettingsError, match="no `base_branch`"):
        parse_repo_settings(body(BLOCK.replace("base_branch: main", "base_branch:")))


def test_parse_refuses_an_unknown_key_so_a_typo_is_not_silently_ignored():
    with pytest.raises(RepoSettingsError, match="unknown key `base_branches`"):
        parse_repo_settings(body(BLOCK + "base_branches: main\n"))


def test_parse_refuses_a_line_that_is_not_key_value():
    with pytest.raises(RepoSettingsError, match="not `key: value`"):
        parse_repo_settings(body(BLOCK + "just words\n"))


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("repo", "other/repo"),
        ("repo", ".."),
        ("repo", "a b"),
        ("base_branch", "../main"),
        ("base_branch", "main/"),
        ("base_branch", "-main"),
        ("base_branch", "release//1"),
        ("base_branch", "release/.hidden"),
        ("base_branch", "main.lock"),
        ("base_branch", "release/v1.lock/x"),
        ("base_branch", "main."),
        ("base_branch", "a..b"),
        ("rules_path", "core//rules.yaml"),
        ("rules_path", "./rules.yaml"),
        ("rules_path", "/etc/rules.yaml"),
        ("rules_path", "core/../../x.yaml"),
        ("rules_path", "core/dir/"),
        ("service_principals_path", "core/a b.yaml"),
    ],
)
def test_parse_refuses_a_value_that_could_leave_its_place_in_the_github_url(key, value):
    block = "".join(f"{key}: {value}\n" if line.startswith(f"{key}:") else line + "\n" for line in BLOCK.splitlines())

    with pytest.raises(RepoSettingsError, match=f"`{key}` of the `data-platform-repo` skill is not usable"):
        parse_repo_settings(body(block))


def test_parse_refuses_one_file_named_for_both_paths():
    block = BLOCK.replace("core/principals.yaml", "core/rules.yaml")

    with pytest.raises(RepoSettingsError, match="same file: core/rules.yaml"):
        parse_repo_settings(body(block))


def test_the_shipped_skill_file_parses_to_the_repository_the_bot_used_before():
    skill = parse_skill_file("18_data_platform_repo.md")

    assert skill.name == "data-platform-repo"
    assert not skill.always
    assert parse_repo_settings(skill.body) == DataPlatformRepo(
        "vireox-data-platform",
        "main",
        "core/platform/configs/prod/access_control/rules_v2.yaml",
        "core/platform/configs/prod/access_control/service_principals.yaml",
    )
