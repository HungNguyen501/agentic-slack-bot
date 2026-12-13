import inspect
from dataclasses import asdict
from unittest.mock import MagicMock, patch

import pytest
from tests.support.access_requests import REPO

from domain.access_control.configs import AccessControlConfigs
from domain.access_control.errors import CheckUnavailableError, RepoSettingsError
from domain.bots.models import BotConfig
from infra.db.access_requests import add_access_request
from service.access_control import submission
from service.access_control.submission import _Lookups, _read_lookups, _request_notes, _resolve_principal, _review_message, _to_verified


def test_verified_fields_are_accepted_by_add_access_request():
    verified = _to_verified({"filter_column": "c", "groups": ["g"]}, "T-1", "Users", "a@b.com", "A", "a@b.com")

    accepted = set(inspect.signature(add_access_request).parameters)

    assert set(asdict(verified)) <= accepted


def test_to_verified_defaults_missing_form_fields():
    verified = _to_verified({}, "T-1", "Users", "a@b.com", "A", "a@b.com")

    assert (verified.filter_column, verified.groups, verified.tags) == ("", [], [])


def test_resolve_principal_service_principal_not_found_is_expected_not_missing():
    assert _resolve_principal("a@b.com", "Service principals", None) == ("svc-a@b.com", "(created on approval)", False)


def test_resolve_principal_user_not_found_is_flagged_missing():
    assert _resolve_principal("a@b.com", "Users", None) == ("a@b.com", "(does not exist)", True)


def test_review_message_counts_sections_and_mentions_reviewers():
    message = _review_message("T-1", "U1", ["U2", "U3"], ["one", "two"])

    assert "2 sub-request(s) for ticket `T-1`" in message
    assert "<@U1>" in message
    assert message.endswith("Please help review: <@U2>, <@U3>")


def test_review_message_falls_back_to_data_team_without_reviewers():
    assert _review_message("T-1", "U1", [], ["one"]).endswith("Please help review: the data team")


KNOWN = _Lookups(people_with_rules={"bob@example.com"}, workspace_groups={"gpt-users"})


def test_notes_say_a_service_principal_will_be_created_and_the_person_is_new():
    notes = _request_notes("jane@example.com", "Service principals", None, ["gpt-users"], KNOWN)

    assert notes == [
        "service principal `svc-jane@example.com` will be created on approval",
        "no access rule yet (the pull request will say New)",
    ]


def test_notes_say_an_existing_principal_and_an_existing_rule():
    notes = _request_notes("bob@example.com", "Service principals", {"id": "1"}, [], KNOWN)

    assert notes == [
        "service principal `svc-bob@example.com` already exists",
        "already has an access rule on the base branch (the pull request will say Existing)",
    ]


def test_notes_flag_a_requested_group_the_workspace_lacks():
    notes = _request_notes("jane@example.com", "Service principals", None, ["gpt-users", "gpt-ghost"], KNOWN)

    assert notes[-1] == ":warning: group `gpt-ghost` does not exist in the workspace and will be skipped on approval"
    assert len(notes) == 3


def test_notes_for_a_user_request_have_no_service_principal_line():
    assert _request_notes("jane@example.com", "Users", None, [], KNOWN) == ["no access rule yet (the pull request will say New)"]


def test_notes_say_could_not_check_when_a_lookup_failed():
    notes = _request_notes("jane@example.com", "Users", None, ["gpt-users"], _Lookups(None, None))

    assert notes == ["could not check whether the person already has an access rule", "could not check the requested groups"]


def test_notes_warn_that_approving_will_reactivate_an_inactive_service_principal():
    notes = _request_notes("bob@example.com", "Service principals", {"id": "1", "active": False}, [], KNOWN)

    assert notes[0] == ":warning: service principal `svc-bob@example.com` exists but is inactive (for example after a cancel); approving will reactivate it"


def test_read_lookups_reads_the_rules_and_the_groups_with_the_note_timeout():
    with (
        patch("service.access_control.submission.data_platform_repo.repo_settings", autospec=True, return_value=REPO),
        patch("service.access_control.submission.access_control_lookups.base_rules_text", autospec=True, return_value="  - user_email: Bob@Example.com\n") as rules,
        patch("service.access_control.submission.access_control_lookups.workspace_group_names", autospec=True, return_value={"gpt-users"}) as groups,
    ):
        lookups = _read_lookups(["gpt-users"])

    rules.assert_called_once_with(REPO, AccessControlConfigs.NOTE_CHECK_TIMEOUT_SECONDS)
    groups.assert_called_once_with(AccessControlConfigs.NOTE_CHECK_TIMEOUT_SECONDS)
    assert lookups == _Lookups({"bob@example.com"}, {"gpt-users"})


def test_read_lookups_leaves_the_rules_unknown_when_the_file_is_not_valid_yaml():
    with (
        patch("service.access_control.submission.data_platform_repo.repo_settings", autospec=True, return_value=REPO),
        patch("service.access_control.submission.access_control_lookups.base_rules_text", autospec=True, return_value="rules: [unclosed\n"),
    ):
        lookups = _read_lookups([])

    assert lookups == _Lookups(None, None)


def test_read_lookups_does_not_list_groups_when_none_are_requested():
    with (
        patch("service.access_control.submission.data_platform_repo.repo_settings", autospec=True, return_value=REPO),
        patch("service.access_control.submission.access_control_lookups.base_rules_text", autospec=True, return_value=""),
        patch("service.access_control.submission.access_control_lookups.workspace_group_names", autospec=True) as groups,
    ):
        lookups = _read_lookups([])

    groups.assert_not_called()
    assert lookups == _Lookups(set(), None)


def test_read_lookups_leaves_a_failed_lookup_empty_without_raising():
    with (
        patch("service.access_control.submission.data_platform_repo.repo_settings", autospec=True, return_value=REPO),
        patch("service.access_control.submission.access_control_lookups.base_rules_text", autospec=True, side_effect=CheckUnavailableError("GitHub: down")),
        patch("service.access_control.submission.access_control_lookups.workspace_group_names", autospec=True, side_effect=CheckUnavailableError("Databricks: slow")),
    ):
        lookups = _read_lookups(["gpt-users"])

    assert lookups == _Lookups(None, None)


def test_read_lookups_leaves_the_rules_empty_when_the_repository_settings_are_unusable():
    with (
        patch("service.access_control.submission.data_platform_repo.repo_settings", autospec=True, side_effect=RepoSettingsError("no block")),
        patch("service.access_control.submission.access_control_lookups.base_rules_text", autospec=True) as rules,
    ):
        lookups = _read_lookups([])

    rules.assert_not_called()
    assert lookups == _Lookups(None, None)


@pytest.fixture(name="posted")
def posted_fixture():
    """Run submit_data_access_request with every outside call stubbed; yields the added requests and the text posted to Slack."""
    bot = MagicMock(spec=BotConfig, bot_id="data-nerd", bot_token="t")
    added = []

    def add(**kwargs):
        added.append(kwargs)
        return MagicMock(id=f"id-{len(added)}", expires_at=MagicMock(strftime=lambda fmt: "2026-12-14 00:00 UTC"))

    posts = []
    with (
        patch("service.access_control.submission.get_access_request_category", autospec=True),
        patch("service.access_control.submission.data_platform_repo.repo_settings", autospec=True, return_value=REPO),
        patch("service.access_control.submission.channel_authorized", autospec=True, return_value=True),
        patch("service.access_control.submission.principals.find_service_principals_by_emails", autospec=True, side_effect=lambda emails: dict.fromkeys(emails)),
        patch("service.access_control.submission.add_access_request", autospec=True, side_effect=add),
        patch("service.access_control.submission.record_thread_messages", autospec=True),
        patch("service.access_control.submission.slack.post_message", autospec=True, side_effect=lambda channel, text, *a, **k: posts.append(text) or "ts"),
        patch("service.access_control.submission.access_control_lookups.base_rules_text", autospec=True, side_effect=CheckUnavailableError("GitHub: down")),
        patch("service.access_control.submission.access_control_lookups.workspace_group_names", autospec=True, return_value={"gpt-users"}),
    ):
        yield bot, added, posts


def test_a_submission_uses_one_normalised_ticket_and_lower_case_emails_and_still_posts_when_a_lookup_fails(posted):
    bot, added, posts = posted
    fields = {"ticket_id": "CENG - 1689", "user_emails": "Jane.Doe@Example.com\njane.doe@example.com", "principal_type": "Service principals", "groups": ["gpt-users"]}

    submission.submit_data_access_request(bot, "C1", "1.0", "U1", "table_row_filter_access", ["U2"], fields)

    assert [(a["ticket_id"], a["user_email"], a["display_name"]) for a in added] == [("CENG-1689", "jane.doe@example.com", "svc-jane.doe@example.com")]
    message = "\n".join(posts)
    assert "for ticket `CENG-1689`" in message
    assert "could not check whether the person already has an access rule" in message
    assert "service principal `svc-jane.doe@example.com` will be created on approval" in message
