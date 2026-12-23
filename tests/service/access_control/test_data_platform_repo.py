import dataclasses
import json
from unittest.mock import MagicMock, patch

import httpx
import pytest
from tests.support.access_requests import REPO, access_request

from domain.access_control.access_control_rules import format_rules_entry
from domain.access_control.configs import AccessControlConfigs
from domain.access_control.errors import NothingToChangeError, PullRequestBaseError, RepoSettingsError, RuleNotRemovableError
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
        gh.get_file.return_value = ("rules:\n", "sha")
        gh.find_open_pull_request.return_value = None
        gh.create_pull_request.return_value = "https://github.com/o/r/pull/9"

        url = data_platform_repo.open_data_access_pr(REPO, "CENG-1", JANE, "snapshot", "title", "body")

    gh.ensure_branch.assert_called_once_with(REPO, "govern/CENG-1")
    gh.get_file.assert_called_once_with(REPO, "configs/rules.yaml", "govern/CENG-1")
    assert [c.args[:3] for c in gh.update_file.call_args_list] == [
        (REPO, "configs/principals.yaml", "govern/CENG-1"),
        (REPO, "configs/rules.yaml", "govern/CENG-1"),
    ]
    assert gh.update_file.call_args_list[1].kwargs["expected_sha"] == "sha"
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
JANE = to_verified(access_request(), "svc-jane@example.com", "app-1")
JANE_RULE = format_rules_entry(JANE)
BOB = dataclasses.replace(JANE, display_name="bob", user_email="bob@example.com")
NEW = dataclasses.replace(JANE, display_name="new", user_email="new@example.com")
BOB_RULE = "  - display_name: bob\n    user_email: bob@example.com\n"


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
            data_platform_repo.open_data_access_pr(REPO, "CENG-1", JANE, "snapshot", "title", "body")

    gh.ensure_branch.assert_not_called()
    gh.update_file.assert_not_called()
    gh.update_pull_request.assert_not_called()


def test_a_rule_edited_before_the_merge_still_counts_as_merged():
    edited = "rules:\n  - display_name: svc-jane-edited\n    user_email: jane@example.com\n    principal: app-1\n    allowed_value: WIDER\n"
    with patch("service.access_control.data_platform_repo.github", autospec=True) as gh:
        gh.result_commit_sha.return_value = "abc123"
        gh.try_get_file.return_value = (edited, "blob")

        assert data_platform_repo.rule_in_merged_pull_request(REPO, 287, ENTRY, "jane@example.com") is True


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


def other_request(**overrides):
    return to_verified(access_request(**overrides), "svc-jane@example.com", "app-1")


def test_the_pull_request_upserts_into_the_rules_of_the_branch():
    existing = "rules:\n" + BOB_RULE + JANE_RULE.replace("[gpt-users]", "[old-group]")
    with patch("service.access_control.data_platform_repo.github", autospec=True) as gh:
        gh.get_file.return_value = (existing, "sha")
        gh.find_open_pull_request.return_value = None
        gh.create_pull_request.return_value = "https://github.com/o/r/pull/9"

        data_platform_repo.open_data_access_pr(REPO, "CENG-1", JANE, None, "title", "body")

    written = gh.update_file.call_args.args[3]
    assert written == "rules:\n" + BOB_RULE + JANE_RULE.replace("[gpt-users]", "[old-group, gpt-users]")
    assert gh.update_file.call_args.kwargs["expected_sha"] == "sha"


FLOW_JANE = (
    "  - {display_name: svc-jane@example.com, user_email: jane@example.com, principal: app-1, filter_column: location_market, allowed_value: MN, "
    "scope_column: company_key, scope_value: example_com, principal_type: Service principals, groups: [gpt-users], tags: [other]}\n"
)


def test_a_rule_that_cannot_be_edited_is_added_as_another_rule_and_the_ticket_is_logged(caplog):
    existing = "rules:\n" + FLOW_JANE
    with patch("service.access_control.data_platform_repo.github", autospec=True) as gh:
        gh.get_file.return_value = (existing, "sha")
        gh.find_open_pull_request.return_value = None
        gh.create_pull_request.return_value = "https://github.com/o/r/pull/9"

        with caplog.at_level("WARNING", logger="service.access_control.data_platform_repo"):
            data_platform_repo.open_data_access_pr(REPO, "CENG-1", JANE, None, "title", "body")

    assert gh.update_file.call_args.args[3] == existing + JANE_RULE
    assert "CENG-1" in caplog.text
    assert "jane@example.com" not in caplog.text


def test_a_request_for_values_the_rules_already_hold_opens_no_pull_request_and_says_so():
    with patch("service.access_control.data_platform_repo.github", autospec=True) as gh:
        gh.get_file.return_value = ("rules:\n" + JANE_RULE, "sha")
        gh.find_open_pull_request.return_value = None
        gh.commits_ahead.return_value = 0

        with pytest.raises(NothingToChangeError):
            data_platform_repo.open_data_access_pr(REPO, "CENG-1", JANE, None, "title", "body")

    gh.update_file.assert_not_called()
    gh.create_pull_request.assert_not_called()


def test_a_kept_branch_with_commits_the_base_branch_lacks_still_gets_its_pull_request():
    with patch("service.access_control.data_platform_repo.github", autospec=True) as gh:
        gh.get_file.return_value = ("rules:\n" + JANE_RULE, "sha")
        gh.find_open_pull_request.return_value = None
        gh.commits_ahead.return_value = 2
        gh.create_pull_request.return_value = "https://github.com/o/r/pull/9"

        url = data_platform_repo.open_data_access_pr(REPO, "CENG-1", JANE, None, "title", "body")

    assert url == "https://github.com/o/r/pull/9"
    gh.commits_ahead.assert_called_with(REPO, REPO.base_branch, "govern/CENG-1")
    gh.delete_branch.assert_not_called()


def test_a_branch_with_nothing_the_base_branch_lacks_is_fast_forwarded_to_it():
    with patch("service.access_control.data_platform_repo.github", autospec=True) as gh:
        gh.branch_exists.return_value = True
        gh.commits_ahead.return_value = 0

        data_platform_repo.refresh_stale_branch(REPO, "CENG-1")

    gh.fast_forward_branch.assert_called_once_with(REPO, "govern/CENG-1")
    gh.delete_branch.assert_not_called()


def test_a_branch_with_commits_of_its_own_is_left_as_it_is():
    with patch("service.access_control.data_platform_repo.github", autospec=True) as gh:
        gh.branch_exists.return_value = True
        gh.commits_ahead.return_value = 2

        data_platform_repo.refresh_stale_branch(REPO, "CENG-1")

    gh.fast_forward_branch.assert_not_called()


def test_a_ticket_without_a_branch_has_nothing_to_refresh():
    with patch("service.access_control.data_platform_repo.github", autospec=True) as gh:
        gh.branch_exists.return_value = False

        data_platform_repo.refresh_stale_branch(REPO, "CENG-1")

    gh.commits_ahead.assert_not_called()
    gh.fast_forward_branch.assert_not_called()


def test_approving_again_writes_nothing_when_the_rule_already_holds_every_value():
    with patch("service.access_control.data_platform_repo.github", autospec=True) as gh:
        gh.get_file.return_value = ("rules:\n" + JANE_RULE, "sha")
        gh.find_open_pull_request.return_value = ("https://github.com/o/r/pull/9", 9, "trunk")

        data_platform_repo.open_data_access_pr(REPO, "CENG-1", JANE, None, "title", "body")

    gh.update_file.assert_not_called()
    gh.update_pull_request.assert_called_once()


def test_remove_rule_deletes_a_rule_the_approval_appended():
    with patch("service.access_control.data_platform_repo.github", autospec=True) as gh:
        gh.try_get_file.return_value = ("rules:\n" + BOB_RULE + JANE_RULE, "sha")
        gh.get_file.return_value = ("rules:\n" + BOB_RULE, "base-sha")

        removed = data_platform_repo.remove_rule(REPO, "CENG-1", JANE, [])

    assert removed is True
    assert gh.update_file.call_args.args[:4] == (REPO, "configs/rules.yaml", "govern/CENG-1", "rules:\n" + BOB_RULE)
    assert gh.update_file.call_args.kwargs["expected_sha"] == "sha"


def test_remove_rule_takes_off_only_what_the_request_added_to_a_rule_the_base_branch_has():
    base = JANE_RULE.replace("[gpt-users]", "[old-group]")
    branch = JANE_RULE.replace("[gpt-users]", "[old-group, gpt-users]")
    with patch("service.access_control.data_platform_repo.github", autospec=True) as gh:
        gh.try_get_file.return_value = ("rules:\n" + branch, "sha")
        gh.get_file.return_value = ("rules:\n" + base, "base-sha")

        assert data_platform_repo.remove_rule(REPO, "CENG-1", JANE, []) is True

    assert gh.update_file.call_args.args[3] == "rules:\n" + base


def test_remove_rule_keeps_the_values_another_request_on_the_ticket_asked_for():
    other = other_request(id="r2", groups=["gpt-users"], tags=["extra"])
    branch = JANE_RULE.replace("[cdp]", "[cdp, extra]")
    with patch("service.access_control.data_platform_repo.github", autospec=True) as gh:
        gh.try_get_file.return_value = ("rules:\n" + branch, "sha")
        gh.get_file.return_value = ("rules:\n", "base-sha")

        assert data_platform_repo.remove_rule(REPO, "CENG-1", JANE, [other]) is True

    assert gh.update_file.call_args.args[3] == "rules:\n" + JANE_RULE.replace("[cdp]", "[extra]")


def test_remove_rule_is_false_and_writes_nothing_when_the_base_branch_grants_everything():
    with patch("service.access_control.data_platform_repo.github", autospec=True) as gh:
        gh.try_get_file.return_value = ("rules:\n" + JANE_RULE, "sha")
        gh.get_file.return_value = ("rules:\n" + JANE_RULE, "base-sha")

        assert data_platform_repo.remove_rule(REPO, "CENG-1", JANE, []) is False

    gh.update_file.assert_not_called()


def test_remove_rule_is_false_when_an_earlier_attempt_already_removed_it():
    with patch("service.access_control.data_platform_repo.github", autospec=True) as gh:
        gh.try_get_file.return_value = ("rules:\n" + BOB_RULE, "sha")
        gh.get_file.return_value = ("rules:\n", "sha")

        assert data_platform_repo.remove_rule(REPO, "CENG-1", JANE, []) is False

    gh.update_file.assert_not_called()


def test_remove_rule_is_false_when_the_branch_is_gone():
    with patch("service.access_control.data_platform_repo.github", autospec=True) as gh:
        gh.try_get_file.return_value = None
        gh.branch_exists.return_value = False

        assert data_platform_repo.remove_rule(REPO, "CENG-1", JANE, []) is False

    gh.update_file.assert_not_called()


def test_remove_rule_refuses_when_the_branch_exists_without_the_rules_file_the_skill_names_now():
    with patch("service.access_control.data_platform_repo.github", autospec=True) as gh:
        gh.try_get_file.return_value = None
        gh.branch_exists.return_value = True

        with pytest.raises(RuleNotRemovableError, match="rules path in the skill changed"):
            data_platform_repo.remove_rule(REPO, "CENG-1", JANE, [])

    gh.update_file.assert_not_called()


@pytest.mark.parametrize(
    "edit",
    [
        lambda rule: rule.replace("svc-jane@example.com", "svc-jane-renamed"),
        lambda rule: rule + "  - display_name: svc-jane@example.com\n    user_email: jane@example.com\n    principal: app-1\n    allowed_value: WIDER\n",
        lambda rule: rule.replace("[cdp]", "[cdp, by-hand]"),
    ],
    ids=["display-name-edited", "another-rule-for-the-person", "tag-added-by-hand"],
)
def test_remove_rule_refuses_what_a_hand_edit_left_for_the_person(edit):
    with patch("service.access_control.data_platform_repo.github", autospec=True) as gh:
        gh.try_get_file.return_value = ("rules:\n" + edit(JANE_RULE), "sha")
        gh.get_file.return_value = ("rules:\n", "sha")

        with pytest.raises(RuleNotRemovableError):
            data_platform_repo.remove_rule(REPO, "CENG-1", JANE, [])

    gh.update_file.assert_not_called()


def test_remove_rule_refuses_a_rules_file_that_is_not_yaml():
    with patch("service.access_control.data_platform_repo.github", autospec=True) as gh:
        gh.try_get_file.return_value = ("rules: [unclosed\n", "sha")
        gh.get_file.return_value = ("rules:\n", "sha")

        with pytest.raises(RuleNotRemovableError):
            data_platform_repo.remove_rule(REPO, "CENG-1", JANE, [])


def test_remove_rule_lets_a_write_conflict_propagate_so_a_file_edited_in_between_is_not_overwritten():
    with patch("service.access_control.data_platform_repo.github", autospec=True) as gh:
        gh.try_get_file.return_value = ("rules:\n" + JANE_RULE, "sha-read")
        gh.get_file.return_value = ("rules:\n", "base-sha")
        gh.update_file.side_effect = httpx.HTTPStatusError("409", request=MagicMock(), response=MagicMock(status_code=409))

        with pytest.raises(httpx.HTTPStatusError):
            data_platform_repo.remove_rule(REPO, "CENG-1", JANE, [])

    assert gh.update_file.call_args.kwargs["expected_sha"] == "sha-read"


@pytest.mark.parametrize(
    ("base", "others", "granted"),
    [
        ("rules:\n" + JANE_RULE, [], True),
        ("rules:\n" + JANE_RULE.replace("[cdp]", "[other]"), [], False),
        ("rules:\n" + JANE_RULE.replace("[cdp]", "[other]"), [other_request(id="r2")], True),
        ("rules:\n" + BOB_RULE, [], False),
        ("rules:\n" + BOB_RULE, [other_request(id="r2")], True),
        ("rules:\n" + JANE_RULE.replace("allowed_value: MN", "allowed_value: CO"), [], False),
        ("rules: [unclosed\n", [], True),
    ],
    ids=["base-has-it", "base-lacks-a-tag", "another-request-adds-the-tag", "no-rule-with-the-key", "another-request-has-the-rule", "other-key", "unreadable"],
)
def test_granted_by_others_asks_whether_the_base_branch_and_the_other_requests_hold_everything_asked_for(base, others, granted):
    with patch("service.access_control.data_platform_repo.github.get_file", autospec=True, return_value=(base, "sha")) as get_file:
        assert data_platform_repo.granted_by_others(REPO, JANE, others) is granted

    get_file.assert_called_once_with(REPO, REPO.rules_path, REPO.base_branch)


def test_the_ticket_branch_is_read_for_a_rule_of_the_email_whose_lists_are_not_texts():
    with patch("service.access_control.data_platform_repo.github", autospec=True) as gh:
        gh.try_get_file.return_value = ("rules:\n" + JANE_RULE.replace("[cdp]", "plain"), "sha")

        assert data_platform_repo.rules_problem_before_principal(REPO, "CENG-1", "jane@example.com") == AccessControlConfigs.APPROVE_RULES_UNREADABLE
        assert data_platform_repo.rules_problem_before_principal(REPO, "CENG-1", "bob@example.com") is None
        assert data_platform_repo.rules_problem(REPO, JANE) == AccessControlConfigs.APPROVE_RULES_UNREADABLE
        assert data_platform_repo.rules_problem(REPO, BOB) is None

    gh.try_get_file.assert_called_with(REPO, REPO.rules_path, f"govern/{JANE.ticket_id}")
    gh.get_file.assert_not_called()


def test_the_base_branch_is_read_instead_when_the_ticket_has_no_branch_yet():
    with patch("service.access_control.data_platform_repo.github", autospec=True) as gh:
        gh.try_get_file.return_value = None
        gh.get_file.return_value = ("rules:\n" + JANE_RULE.replace("[cdp]", "plain"), "sha")

        assert data_platform_repo.rules_problem(REPO, JANE) == AccessControlConfigs.APPROVE_RULES_UNREADABLE

    gh.get_file.assert_called_once_with(REPO, REPO.rules_path, REPO.base_branch)


@pytest.mark.parametrize("content", ["rules: []\n", "rules:\n  - user_email: jane@example.com\nmetadata:\n  a: b\n"], ids=["empty-flow-list", "ends-with-another-key"])
def test_a_file_no_rule_can_be_appended_to_is_a_problem_for_an_email_with_no_rule_yet(content):
    with patch("service.access_control.data_platform_repo.github", autospec=True) as gh:
        gh.try_get_file.return_value = (content, "sha")

        assert data_platform_repo.rules_problem_before_principal(REPO, "CENG-1", "new@example.com") == AccessControlConfigs.APPROVE_RULES_NOT_EDITABLE
        assert data_platform_repo.rules_problem(REPO, NEW) == AccessControlConfigs.APPROVE_RULES_NOT_EDITABLE


@pytest.mark.parametrize("content", ["rules: [unclosed\n", "rules:\n  - user_email: a\nrules: []\n"], ids=["not-yaml", "repeated-key"])
def test_a_file_that_is_not_readable_as_rules_is_a_refusal_not_an_error_whichever_branch_it_is_on(content):
    with patch("service.access_control.data_platform_repo.github", autospec=True) as gh:
        gh.try_get_file.return_value = (content, "sha")

        assert data_platform_repo.rules_problem_before_principal(REPO, "CENG-1", "jane@example.com") == AccessControlConfigs.APPROVE_RULES_NOT_EDITABLE
        assert data_platform_repo.rules_problem(REPO, JANE) == AccessControlConfigs.APPROVE_RULES_NOT_EDITABLE


def test_a_file_a_rule_can_be_appended_to_is_no_problem_for_a_new_email_or_one_with_a_rule():
    with patch("service.access_control.data_platform_repo.github", autospec=True) as gh:
        gh.try_get_file.return_value = ("rules:\n" + JANE_RULE, "sha")

        assert data_platform_repo.rules_problem_before_principal(REPO, "CENG-1", "new@example.com") is None
        assert data_platform_repo.rules_problem_before_principal(REPO, "CENG-1", "jane@example.com") is None
        assert data_platform_repo.rules_problem(REPO, NEW) is None
        assert data_platform_repo.rules_problem(REPO, JANE) is None


def test_the_pre_flight_leaves_an_email_with_a_rule_to_the_resolved_identity_when_the_file_ends_with_another_key():
    """The stored identity has no rule here and would be appended (impossible), but the identity the principal resolves to has one to edit."""
    content = "rules:\n" + JANE_RULE + "metadata:\n  a: b\n"
    stale = dataclasses.replace(JANE, principal="app-stale")
    with patch("service.access_control.data_platform_repo.github", autospec=True) as gh:
        gh.try_get_file.return_value = (content, "sha")

        assert data_platform_repo.rules_problem_before_principal(REPO, "CENG-1", "jane@example.com") is None
        assert data_platform_repo.rules_problem(REPO, stale) == AccessControlConfigs.APPROVE_RULES_NOT_EDITABLE
        assert data_platform_repo.rules_problem(REPO, JANE) is None


def test_an_email_with_a_rule_in_a_flow_list_is_a_problem_when_its_request_needs_a_rule_of_its_own():
    mapping = {
        "display_name": JANE.display_name, "user_email": JANE.user_email, "principal": JANE.principal, "filter_column": JANE.filter_column,
        "allowed_value": JANE.allowed_value, "scope_column": JANE.scope_column, "scope_value": JANE.scope_value, "groups": ["cdp"], "tags": [],
        "principal_type": JANE.principal_type,
    }  # fmt: skip
    flow = f"rules: [{json.dumps(mapping)}]\n"
    with patch("service.access_control.data_platform_repo.github", autospec=True) as gh:
        gh.try_get_file.return_value = (flow, "sha")

        assert data_platform_repo.rules_problem(REPO, dataclasses.replace(JANE, scope_value="other")) == AccessControlConfigs.APPROVE_RULES_NOT_EDITABLE


def _snapshot_world(gh, snapshot_on_branch, snapshot_on_base):
    rules = "rules:\n" + JANE_RULE
    gh.get_file.return_value = (rules, "sha")
    gh.find_open_pull_request.return_value = None
    gh.create_pull_request.return_value = "https://github.com/o/r/pull/9"
    gh.commits_ahead.return_value = 0 if snapshot_on_branch == snapshot_on_base else 1
    files = {"branch": snapshot_on_branch, "base": snapshot_on_base}

    def try_get_file(repo, path, ref):
        text = files["base" if ref == repo.base_branch else "branch"] if path == repo.service_principals_path else None
        return None if text is None else (text, "s")

    gh.try_get_file.side_effect = try_get_file


def test_a_service_principal_request_whose_rules_and_snapshot_are_already_in_the_base_branch_opens_no_pull_request():
    with patch("service.access_control.data_platform_repo.github", autospec=True) as gh:
        _snapshot_world(gh, "snapshot", "snapshot")

        with pytest.raises(NothingToChangeError):
            data_platform_repo.open_data_access_pr(REPO, "CENG-1", JANE, "snapshot", "title", "body")

    gh.update_file.assert_not_called()
    gh.create_pull_request.assert_not_called()


def test_an_unchanged_snapshot_on_the_branch_is_not_written_again_but_one_the_base_lacks_still_gets_its_pull_request():
    with patch("service.access_control.data_platform_repo.github", autospec=True) as gh:
        _snapshot_world(gh, "snapshot", "older snapshot")

        url = data_platform_repo.open_data_access_pr(REPO, "CENG-1", JANE, "snapshot", "title", "body")

    gh.update_file.assert_not_called()
    assert url == "https://github.com/o/r/pull/9"


def test_a_changed_snapshot_is_written():
    with patch("service.access_control.data_platform_repo.github", autospec=True) as gh:
        _snapshot_world(gh, "older snapshot", "older snapshot")

        data_platform_repo.open_data_access_pr(REPO, "CENG-1", JANE, "snapshot", "title", "body")

    assert [c.args[1] for c in gh.update_file.call_args_list] == [REPO.service_principals_path]


def test_a_failed_refresh_of_the_open_pull_requests_text_does_not_fail_the_approval_whose_rule_is_already_on_its_branch(caplog):
    with patch("service.access_control.data_platform_repo.github", autospec=True) as gh:
        gh.get_file.return_value = ("rules:\n", "sha")
        gh.find_open_pull_request.return_value = ("https://github.com/o/r/pull/9", 9, "trunk")
        gh.update_pull_request.side_effect = httpx.ConnectError("down")

        url = data_platform_repo.open_data_access_pr(REPO, "CENG-1", JANE, None, "title", "body")

    gh.update_file.assert_called_once()
    assert url == "https://github.com/o/r/pull/9"
    assert "could not refresh the title and body" in caplog.text


def test_a_failed_snapshot_write_leaves_the_rule_unpublished_on_an_open_pull_requests_branch():
    with patch("service.access_control.data_platform_repo.github", autospec=True) as gh:
        gh.get_file.return_value = ("rules:\n", "sha")
        gh.find_open_pull_request.return_value = ("https://github.com/o/r/pull/9", 9, "trunk")
        gh.try_get_file.return_value = ("old snapshot", "blob")
        gh.update_file.side_effect = httpx.ConnectError("down")

        with pytest.raises(httpx.ConnectError):
            data_platform_repo.open_data_access_pr(REPO, "CENG-1", JANE, "snapshot", "title", "body")

    assert [c.args[1] for c in gh.update_file.call_args_list] == ["configs/principals.yaml"]


def _rule_write_fails(gh, restore_error=None):
    gh.get_file.return_value = ("rules:\n", "sha")
    gh.find_open_pull_request.return_value = ("https://github.com/o/r/pull/9", 9, "trunk")
    gh.try_get_file.return_value = ("old snapshot", "blob")

    def update_file(repo, path, branch, content, message, **kwargs):
        if path == "configs/rules.yaml":
            raise httpx.ConnectError("conflict")
        if "Restore" in message and restore_error:
            raise restore_error

    gh.update_file.side_effect = update_file


def test_a_snapshot_written_before_a_failed_rule_write_is_put_back_on_the_branch():
    with patch("service.access_control.data_platform_repo.github", autospec=True) as gh:
        _rule_write_fails(gh)

        with pytest.raises(httpx.ConnectError):
            data_platform_repo.open_data_access_pr(REPO, "CENG-1", JANE, "snapshot", "title", "body")

    written = [(c.args[1], c.args[3]) for c in gh.update_file.call_args_list]
    assert written == [
        ("configs/principals.yaml", "snapshot"),
        ("configs/rules.yaml", "rules:\n" + format_rules_entry(JANE)),
        ("configs/principals.yaml", "old snapshot"),
    ]


def test_a_failed_restore_of_the_snapshot_does_not_hide_the_failure_of_the_rule_write(caplog):
    with patch("service.access_control.data_platform_repo.github", autospec=True) as gh:
        _rule_write_fails(gh, restore_error=httpx.ReadTimeout("slow"))

        with pytest.raises(httpx.ConnectError):
            data_platform_repo.open_data_access_pr(REPO, "CENG-1", JANE, "snapshot", "title", "body")

    assert "could not restore configs/principals.yaml" in caplog.text


def test_a_snapshot_that_already_held_the_new_content_is_not_rewritten_when_the_rule_write_fails():
    with patch("service.access_control.data_platform_repo.github", autospec=True) as gh:
        _rule_write_fails(gh)
        gh.try_get_file.return_value = ("snapshot", "blob")

        with pytest.raises(httpx.ConnectError):
            data_platform_repo.open_data_access_pr(REPO, "CENG-1", JANE, "snapshot", "title", "body")

    assert [c.args[1] for c in gh.update_file.call_args_list] == ["configs/rules.yaml"]


def _pull_request_creation_fails(gh, snapshot=("old snapshot", "blob")):
    gh.get_file.return_value = ("rules:\n", "sha")
    gh.find_open_pull_request.return_value = None
    gh.try_get_file.return_value = snapshot
    gh.create_pull_request.side_effect = httpx.ReadTimeout("slow")


def test_the_rule_and_snapshot_are_put_back_when_the_pull_request_cannot_be_opened():
    with patch("service.access_control.data_platform_repo.github", autospec=True) as gh:
        _pull_request_creation_fails(gh)

        with pytest.raises(httpx.ReadTimeout):
            data_platform_repo.open_data_access_pr(REPO, "CENG-1", JANE, "snapshot", "title", "body")

    written = [(c.args[1], c.args[3]) for c in gh.update_file.call_args_list]
    assert written[2:] == [("configs/rules.yaml", "rules:\n"), ("configs/principals.yaml", "old snapshot")]


def test_a_snapshot_the_attempt_created_is_deleted_when_the_pull_request_cannot_be_opened():
    with patch("service.access_control.data_platform_repo.github", autospec=True) as gh:
        _pull_request_creation_fails(gh, snapshot=None)

        with pytest.raises(httpx.ReadTimeout):
            data_platform_repo.open_data_access_pr(REPO, "CENG-1", JANE, "snapshot", "title", "body")

    gh.delete_file.assert_called_once()
    assert gh.delete_file.call_args.args[1:3] == ("configs/principals.yaml", "govern/CENG-1")


def test_a_pull_request_created_despite_a_lost_reply_is_used_and_nothing_is_put_back():
    with patch("service.access_control.data_platform_repo.github", autospec=True) as gh:
        _pull_request_creation_fails(gh)
        gh.find_open_pull_request.side_effect = [None, ("https://github.com/o/r/pull/9", 9, "trunk")]

        url = data_platform_repo.open_data_access_pr(REPO, "CENG-1", JANE, "snapshot", "title", "body")

    assert url == "https://github.com/o/r/pull/9"
    assert [c.args[1] for c in gh.update_file.call_args_list] == ["configs/principals.yaml", "configs/rules.yaml"]


def test_a_pull_request_that_cannot_be_looked_up_after_a_failed_creation_still_has_the_attempts_files_put_back():
    with patch("service.access_control.data_platform_repo.github", autospec=True) as gh:
        _pull_request_creation_fails(gh)
        gh.find_open_pull_request.side_effect = [None, httpx.ConnectError("down")]

        with pytest.raises(httpx.ConnectError):
            data_platform_repo.open_data_access_pr(REPO, "CENG-1", JANE, "snapshot", "title", "body")

    assert [c.args[1] for c in gh.update_file.call_args_list][2:] == ["configs/rules.yaml", "configs/principals.yaml"]
