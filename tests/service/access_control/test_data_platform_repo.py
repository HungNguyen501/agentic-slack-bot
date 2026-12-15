from unittest.mock import MagicMock, patch

import httpx
import pytest
from tests.support.access_requests import REPO, access_request

from domain.access_control.configs import AccessControlConfigs
from domain.access_control.errors import PullRequestBaseError, RepoSettingsError, RuleNotRemovableError
from domain.skills.models import AgentSkill
from service.access_control import data_platform_repo
from service.access_control.verified import to_verified


def test_branch_name_keeps_a_normalised_ticket_id_whole():
    assert data_platform_repo._branch_name("CENG-1689") == "govern/CENG-1689"


def test_branch_name_of_an_untidy_ticket_id_differs_from_the_normalised_one():
    assert data_platform_repo._branch_name("CENG - 1689") != data_platform_repo._branch_name("CENG-1689")


def test_base_rule_emails_reads_the_base_branch_and_lower_cases():
    with patch("service.access_control.data_platform_repo.github.get_file", autospec=True, return_value=("  - user_email: Jane@Example.com\n", "sha")) as get_file:
        emails = data_platform_repo.base_rule_emails(REPO)

    get_file.assert_called_once_with(REPO, REPO.rules_path, REPO.base_branch)
    assert emails == {"jane@example.com"}


SKILL_BODY = """# Settings

```config
repo: data-platform
base_branch: trunk
rules_path: configs/rules.yaml
service_principals_path: configs/principals.yaml
```
"""


def test_repo_settings_reads_the_named_skill_and_parses_its_config_block():
    skill = AgentSkill(name="data-platform-repo", filename="18.md", body=SKILL_BODY)

    with patch("service.access_control.data_platform_repo.agent_skills.get_by_name", autospec=True, return_value=skill) as get_by_name:
        repo = data_platform_repo.repo_settings()

    get_by_name.assert_called_once_with(AccessControlConfigs.REPO_SETTINGS_SKILL)
    assert repo == REPO


def test_repo_settings_refuses_when_the_skill_was_never_synced():
    with (
        patch("service.access_control.data_platform_repo.agent_skills.get_by_name", autospec=True, return_value=None),
        pytest.raises(RepoSettingsError, match="skills sync"),
    ):
        data_platform_repo.repo_settings()


def test_repo_settings_refuses_a_skill_whose_block_is_unusable():
    skill = AgentSkill(name="data-platform-repo", filename="18.md", body="no block here")

    with (
        patch("service.access_control.data_platform_repo.agent_skills.get_by_name", autospec=True, return_value=skill),
        pytest.raises(RepoSettingsError, match="no ```config block"),
    ):
        data_platform_repo.repo_settings()


def test_the_pull_request_opens_on_the_branch_files_and_base_of_the_settings():
    with (
        patch("service.access_control.data_platform_repo.github", autospec=True) as gh,
    ):
        gh.get_file.return_value = ("existing\n", "sha")
        gh.find_open_pull_request.return_value = None
        gh.create_pull_request.return_value = "https://github.com/o/r/pull/9"

        url = data_platform_repo.open_data_access_pr(REPO, "CENG-1", "jane@example.com", "  - user_email: jane@example.com\n", "snapshot", "title", "body")

    gh.ensure_branch.assert_called_once_with(REPO, "govern/CENG-1")
    gh.get_file.assert_called_once_with(REPO, "configs/rules.yaml", "govern/CENG-1")
    assert [c.args[:3] for c in gh.update_file.call_args_list] == [
        (REPO, "configs/rules.yaml", "govern/CENG-1"),
        (REPO, "configs/principals.yaml", "govern/CENG-1"),
    ]
    assert gh.update_file.call_args_list[0].kwargs["expected_sha"] == "sha"
    assert url == "https://github.com/o/r/pull/9"


def test_repo_settings_or_refusal_returns_the_settings_when_they_are_usable():
    with patch("service.access_control.data_platform_repo.repo_settings", autospec=True, return_value=REPO):
        assert data_platform_repo.repo_settings_or_refusal() == REPO


def test_repo_settings_or_refusal_returns_the_reply_text_when_they_are_not():
    with patch("service.access_control.data_platform_repo.repo_settings", autospec=True, side_effect=RepoSettingsError("no block")):
        reply = data_platform_repo.repo_settings_or_refusal()

    assert reply == AccessControlConfigs.REPO_SETTINGS_UNAVAILABLE.format(reason="no block")


def test_pull_request_text_marks_each_request_existing_or_new_by_the_rules_on_the_base_branch():
    jane = access_request(user_email="jane@example.com", ticket_id="CENG-1")
    bob = access_request(user_email="bob@example.com", ticket_id="CENG-1")
    members = [(to_verified(jane, jane.display_name, jane.principal), "U1"), (to_verified(bob, bob.display_name, bob.principal), "U2")]

    title, body = data_platform_repo.pull_request_text("CENG-1", members, {"jane@example.com"})

    assert "CENG-1" in title
    assert "- **Existing** `jane@example.com`" in body
    assert "- **New** `bob@example.com`" in body


ENTRY = "  - display_name: svc-jane\n    user_email: jane@example.com\n    principal: app-1\n"


def test_remove_rule_commits_the_file_without_the_entry():
    with patch("service.access_control.data_platform_repo.github", autospec=True) as gh:
        gh.try_get_file.return_value = ("rules:\n" + ENTRY, "sha")
        gh.get_file.return_value = ("rules:\n", "base-sha")

        removed = data_platform_repo.remove_rule(REPO, "CENG-1", ENTRY, "jane@example.com", [])

    assert removed is True
    assert gh.update_file.call_args.args[:4] == (REPO, "configs/rules.yaml", "govern/CENG-1", "rules:\n")
    assert gh.update_file.call_args.kwargs["expected_sha"] == "sha"


def test_remove_rule_is_false_when_an_earlier_attempt_already_removed_it():
    with patch("service.access_control.data_platform_repo.github", autospec=True) as gh:
        gh.try_get_file.return_value = ("rules:\n  - user_email: bob@example.com\n", "sha")
        gh.get_file.return_value = ("rules:\n", "sha")

        assert data_platform_repo.remove_rule(REPO, "CENG-1", ENTRY, "jane@example.com", []) is False

    gh.update_file.assert_not_called()


def test_remove_rule_is_false_when_the_branch_is_gone():
    with patch("service.access_control.data_platform_repo.github", autospec=True) as gh:
        gh.try_get_file.return_value = None
        gh.branch_exists.return_value = False

        assert data_platform_repo.remove_rule(REPO, "CENG-1", ENTRY, "jane@example.com", []) is False

    gh.update_file.assert_not_called()


def test_remove_rule_refuses_when_the_branch_exists_without_the_rules_file_the_skill_names_now():
    with patch("service.access_control.data_platform_repo.github", autospec=True) as gh:
        gh.try_get_file.return_value = None
        gh.branch_exists.return_value = True

        with pytest.raises(RuleNotRemovableError, match="rules path in the skill changed"):
            data_platform_repo.remove_rule(REPO, "CENG-1", ENTRY, "jane@example.com", [])

    gh.update_file.assert_not_called()


@pytest.mark.parametrize(
    "edited",
    [
        'rules:\n  - display_name: "svc-jane-renamed"\n    user_email: "jane@example.com"\n    principal: app-1\n',
        "rules:\n  - display_name: svc-jane\n    user_email: jane@example.com\n    principal: app-1\n    allowed_value: WIDER\n",
    ],
    ids=["display-name-edited", "access-value-edited"],
)
def test_remove_rule_refuses_a_rule_for_the_person_that_an_edit_changed(edited):
    with patch("service.access_control.data_platform_repo.github", autospec=True) as gh:
        gh.try_get_file.return_value = (edited, "sha")
        gh.get_file.return_value = ("rules:\n", "sha")

        with pytest.raises(RuleNotRemovableError):
            data_platform_repo.remove_rule(REPO, "CENG-1", ENTRY, "jane@example.com", [])

    gh.update_file.assert_not_called()


def test_remove_rule_refuses_when_a_copy_of_the_entry_sits_in_a_literal_scalar_beside_the_real_rule():
    content = "example: |2\n" + ENTRY + "rules:\n" + ENTRY
    with patch("service.access_control.data_platform_repo.github", autospec=True) as gh:
        gh.try_get_file.return_value = (content, "sha")
        gh.get_file.return_value = ("rules:\n", "sha")

        with pytest.raises(RuleNotRemovableError):
            data_platform_repo.remove_rule(REPO, "CENG-1", ENTRY, "jane@example.com", [])

    gh.update_file.assert_not_called()


def test_remove_rule_leaves_a_rule_the_base_branch_has_in_another_formatting():
    reformatted = 'rules:\n  - display_name: "svc-jane"\n    user_email: "jane@example.com"\n    principal: app-1\n'
    with patch("service.access_control.data_platform_repo.github", autospec=True) as gh:
        gh.try_get_file.return_value = (reformatted, "sha")
        gh.get_file.return_value = ("rules:\n" + ENTRY, "sha")

        assert data_platform_repo.remove_rule(REPO, "CENG-1", ENTRY, "jane@example.com", []) is False

    gh.get_file.assert_called_once_with(REPO, REPO.rules_path, REPO.base_branch)
    gh.update_file.assert_not_called()


def test_remove_rule_leaves_a_rule_another_request_on_the_ticket_wrote_in_another_formatting():
    other_entry = "  - display_name: svc-jane\n    user_email: jane@example.com\n    principal: app-1\n"
    reformatted = 'rules:\n  - principal: app-1\n    user_email: "jane@example.com"\n    display_name: svc-jane\n'
    with patch("service.access_control.data_platform_repo.github", autospec=True) as gh:
        gh.try_get_file.return_value = (reformatted, "sha")
        gh.get_file.return_value = ("rules:\n", "sha")

        assert data_platform_repo.remove_rule(REPO, "CENG-1", ENTRY, "jane@example.com", [other_entry]) is False

    gh.update_file.assert_not_called()


@pytest.mark.parametrize(
    ("base", "expected"),
    [
        ("rules:\n" + ENTRY, True),
        ('rules:\n  - principal: app-1\n    user_email: "jane@example.com"\n    display_name: svc-jane\n', True),
        ("rules:\n  - user_email: bob@example.com\n", False),
    ],
    ids=["exact", "another-formatting", "other-person"],
)
def test_rule_on_base_branch_looks_for_the_rule_of_the_entry_on_the_base_branch(base, expected):
    with patch("service.access_control.data_platform_repo.github.get_file", autospec=True, return_value=(base, "sha")) as get_file:
        assert data_platform_repo.rule_on_base_branch(REPO, ENTRY, "jane@example.com") is expected

    get_file.assert_called_once_with(REPO, REPO.rules_path, REPO.base_branch)


PR_OPEN = "https://github.com/100xteam-ai/data-platform/pull/3"
PR_MERGED = "https://github.com/100xteam-ai/data-platform/pull/4"
PR_OTHER_REPO = "https://github.com/100xteam-ai/other-repo/pull/5"


def test_closed_pull_request_urls_keeps_only_those_of_this_repository_found_closed_without_merging():
    states = {3: "closed", 4: "merged", 6: "open"}
    with patch("service.access_control.data_platform_repo.pull_request_state", autospec=True, side_effect=lambda repo, number: states[number]):
        closed = data_platform_repo.closed_pull_request_urls(
            REPO, {PR_OPEN, PR_MERGED, PR_OTHER_REPO, "https://github.com/100xteam-ai/data-platform/pull/6", "no pull request here"}
        )

    assert closed == [PR_OPEN]


def test_remove_rule_removes_a_duplicated_copy_too():
    with patch("service.access_control.data_platform_repo.github", autospec=True) as gh:
        gh.try_get_file.return_value = ("rules:\n" + ENTRY + ENTRY, "sha")
        gh.get_file.return_value = ("rules:\n", "base-sha")

        assert data_platform_repo.remove_rule(REPO, "CENG-1", ENTRY, "jane@example.com", []) is True

    assert gh.update_file.call_args.args[3] == "rules:\n"


def test_remove_rule_refuses_before_writing_when_an_edited_copy_would_stay_on_the_branch():
    edited_copy = "  - display_name: svc-jane\n    user_email: jane@example.com\n    principal: app-1\n    allowed_value: WIDER\n"
    with patch("service.access_control.data_platform_repo.github", autospec=True) as gh:
        gh.try_get_file.return_value = ("rules:\n" + ENTRY + edited_copy, "sha")
        gh.get_file.return_value = ("rules:\n", "base-sha")

        with pytest.raises(RuleNotRemovableError):
            data_platform_repo.remove_rule(REPO, "CENG-1", ENTRY, "jane@example.com", [])

    gh.update_file.assert_not_called()


def test_remove_rule_lets_a_write_conflict_propagate_so_a_file_edited_in_between_is_not_overwritten():
    with patch("service.access_control.data_platform_repo.github", autospec=True) as gh:
        gh.try_get_file.return_value = ("rules:\n" + ENTRY, "sha-read")
        gh.get_file.return_value = ("rules:\n", "base-sha")
        gh.update_file.side_effect = httpx.HTTPStatusError("409", request=MagicMock(), response=MagicMock(status_code=409))

        with pytest.raises(httpx.HTTPStatusError):
            data_platform_repo.remove_rule(REPO, "CENG-1", ENTRY, "jane@example.com", [])

    assert gh.update_file.call_args.kwargs["expected_sha"] == "sha-read"


@pytest.mark.parametrize(
    ("at_merge", "expected"),
    [
        ("rules:\n" + ENTRY, True),
        ("rules:\n  - user_email: bob@example.com\n", False),
    ],
    ids=["rule-merged", "rule-left-out"],
)
def test_the_merged_result_is_read_at_the_commit_the_pull_request_produced(at_merge, expected):
    with patch("service.access_control.data_platform_repo.github", autospec=True) as gh:
        gh.result_commit_sha.return_value = "abc123"
        gh.try_get_file.return_value = (at_merge, "blob")

        assert data_platform_repo.rule_in_merged_pull_request(REPO, 287, ENTRY, "jane@example.com") is expected

    gh.result_commit_sha.assert_called_once_with(REPO, 287)
    gh.try_get_file.assert_called_once_with(REPO, REPO.rules_path, "abc123")


def test_a_rule_edited_on_the_base_branch_after_the_merge_does_not_change_what_the_merge_held():
    with patch("service.access_control.data_platform_repo.github", autospec=True) as gh:
        gh.result_commit_sha.return_value = "abc123"
        gh.try_get_file.return_value = ("rules:\n" + ENTRY, "blob")
        gh.get_file.return_value = ("rules:\n  - user_email: jane@example.com\n    allowed_value: EDITED\n", "sha")

        assert data_platform_repo.rule_in_merged_pull_request(REPO, 287, ENTRY, "jane@example.com") is True

    gh.get_file.assert_not_called()


@pytest.mark.parametrize(("sha", "file"), [(None, ("rules:\n", "blob")), ("abc123", None)], ids=["no-merge-commit", "no-rules-file-at-it"])
def test_a_merged_result_that_cannot_be_read_counts_as_holding_the_rule(sha, file):
    with patch("service.access_control.data_platform_repo.github", autospec=True) as gh:
        gh.result_commit_sha.return_value = sha
        gh.try_get_file.return_value = file

        assert data_platform_repo.rule_in_merged_pull_request(REPO, 287, ENTRY, "jane@example.com") is True


def test_an_open_pull_request_on_the_configured_base_branch_is_reused():
    with patch("service.access_control.data_platform_repo.github", autospec=True) as gh:
        gh.find_open_pull_request.return_value = ("https://github.com/o/r/pull/3", 3, "trunk")

        assert data_platform_repo.check_open_pull_request(REPO, "CENG-1") == ("https://github.com/o/r/pull/3", 3)


@pytest.mark.parametrize("exists", [True, False])
def test_ticket_branch_exists_asks_github_for_the_tickets_branch(exists):
    with patch("service.access_control.data_platform_repo.github", autospec=True) as gh:
        gh.branch_exists.return_value = exists

        assert data_platform_repo.ticket_branch_exists(REPO, "CENG-1") is exists

    assert gh.branch_exists.call_args.args[1].endswith("CENG-1")


@pytest.mark.parametrize(
    "file, branch_exists, lacks",
    [(("text", "sha"), True, False), (None, True, True), (None, False, False)],
    ids=["file-there", "branch-without-the-file", "no-branch"],
)
def test_ticket_branch_lacks_rules_file_only_for_a_branch_that_exists_without_it(file, branch_exists, lacks):
    with patch("service.access_control.data_platform_repo.github", autospec=True) as gh:
        gh.try_get_file.return_value = file
        gh.branch_exists.return_value = branch_exists

        assert data_platform_repo.ticket_branch_lacks_rules_file(REPO, "CENG-1") is lacks

    assert gh.try_get_file.call_args.args[1] == REPO.rules_path


def test_no_open_pull_request_is_none():
    with patch("service.access_control.data_platform_repo.github", autospec=True) as gh:
        gh.find_open_pull_request.return_value = None

        assert data_platform_repo.check_open_pull_request(REPO, "CENG-1") is None


def test_an_open_pull_request_on_another_base_branch_than_the_settings_name_is_refused():
    with patch("service.access_control.data_platform_repo.github", autospec=True) as gh:
        gh.find_open_pull_request.return_value = ("https://github.com/o/r/pull/3", 3, "main")

        with pytest.raises(PullRequestBaseError) as caught:
            data_platform_repo.check_open_pull_request(REPO, "CENG-1")

    assert (caught.value.pr_url, caught.value.base) == ("https://github.com/o/r/pull/3", "main")


def test_opening_the_pull_request_writes_nothing_when_the_open_one_targets_another_base_branch():
    with patch("service.access_control.data_platform_repo.github", autospec=True) as gh:
        gh.find_open_pull_request.return_value = ("https://github.com/o/r/pull/3", 3, "main")

        with pytest.raises(PullRequestBaseError):
            data_platform_repo.open_data_access_pr(REPO, "CENG-1", "jane@example.com", ENTRY, "snapshot", "title", "body")

    gh.ensure_branch.assert_not_called()
    gh.update_file.assert_not_called()
    gh.update_pull_request.assert_not_called()


def test_a_rule_edited_before_the_merge_still_counts_as_merged():
    edited = "rules:\n  - display_name: svc-jane-edited\n    user_email: jane@example.com\n    principal: app-1\n    allowed_value: WIDER\n"
    with patch("service.access_control.data_platform_repo.github", autospec=True) as gh:
        gh.result_commit_sha.return_value = "abc123"
        gh.try_get_file.return_value = (edited, "blob")

        assert data_platform_repo.rule_in_merged_pull_request(REPO, 287, ENTRY, "jane@example.com") is True


def test_check_retained_rules_accepts_a_branch_that_holds_only_what_the_base_and_the_other_requests_account_for():
    with patch("service.access_control.data_platform_repo.github", autospec=True) as gh:
        gh.try_get_file.return_value = ("rules:\n" + ENTRY, "sha")
        gh.get_file.return_value = ("rules:\n" + ENTRY, "base-sha")

        data_platform_repo.check_retained_rules(REPO, "CENG-1", "jane@example.com", [])

    gh.update_file.assert_not_called()


def test_check_retained_rules_refuses_a_rule_that_was_edited_on_the_branch():
    edited = "rules:\n  - display_name: svc-jane-edited\n    user_email: jane@example.com\n    principal: app-1\n    allowed_value: WIDER\n"
    with patch("service.access_control.data_platform_repo.github", autospec=True) as gh:
        gh.try_get_file.return_value = (edited, "sha")
        gh.get_file.return_value = ("rules:\n" + ENTRY, "base-sha")

        with pytest.raises(RuleNotRemovableError):
            data_platform_repo.check_retained_rules(REPO, "CENG-1", "jane@example.com", [ENTRY])


@pytest.mark.parametrize(("branch_exists", "raises"), [(True, True), (False, False)], ids=["no-rules-file-on-a-branch", "branch-gone"])
def test_check_retained_rules_without_the_rules_file(branch_exists, raises):
    with patch("service.access_control.data_platform_repo.github", autospec=True) as gh:
        gh.try_get_file.return_value = None
        gh.branch_exists.return_value = branch_exists

        if raises:
            with pytest.raises(RuleNotRemovableError, match="rules path in the skill changed"):
                data_platform_repo.check_retained_rules(REPO, "CENG-1", "jane@example.com", [])
        else:
            data_platform_repo.check_retained_rules(REPO, "CENG-1", "jane@example.com", [])


OLD_SETTINGS = {"name": "old-repo", "base_branch": "main", "rules_path": "r.yaml", "service_principals_path": "p.yaml"}


def test_a_requests_pull_request_is_read_under_the_settings_it_was_approved_with():
    with patch("service.access_control.data_platform_repo.pull_request_state", autospec=True, return_value="merged") as state:
        merged = data_platform_repo.request_pull_request_merged(OLD_SETTINGS, "https://github.com/100xteam-ai/old-repo/pull/7")

    assert merged is True
    state.assert_called_once_with(data_platform_repo.DataPlatformRepo(**OLD_SETTINGS), 7)


@pytest.mark.parametrize(
    ("settings", "url"),
    [
        (None, "https://github.com/100xteam-ai/old-repo/pull/7"),
        (OLD_SETTINGS, None),
        (OLD_SETTINGS, "https://github.com/100xteam-ai/another-repo/pull/7"),
        ({"name": "old-repo"}, "https://github.com/100xteam-ai/old-repo/pull/7"),
    ],
    ids=["no-settings", "no-url", "url-in-another-repository", "settings-of-another-shape"],
)
def test_a_pull_request_that_cannot_be_located_is_not_taken_for_merged(settings, url):
    with patch("service.access_control.data_platform_repo.pull_request_state", autospec=True) as state:
        assert data_platform_repo.request_pull_request_merged(settings, url) is False

    state.assert_not_called()


@pytest.mark.parametrize(
    "open_pull_request, expected",
    [
        (None, None),
        (("https://github.com/o/r/pull/3", 3, "trunk"), None),
        (("https://github.com/o/r/pull/9", 9, "trunk"), "https://github.com/o/r/pull/9"),
        (("https://github.com/o/r/pull/9", 9, "main"), "https://github.com/o/r/pull/9"),
    ],
    ids=["none-open", "the-recorded-one", "another-one", "another-on-another-base"],
)
def test_another_open_pull_request_on_the_ticket_branch_is_found_by_number(open_pull_request, expected):
    with patch("service.access_control.data_platform_repo.github", autospec=True) as gh:
        gh.find_open_pull_request.return_value = open_pull_request

        assert data_platform_repo.other_open_pull_request(REPO, "CENG-1", 3) == expected

    gh.find_open_pull_request.assert_called_once_with(REPO, "govern/CENG-1")
