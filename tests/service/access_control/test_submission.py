import inspect
import time
from dataclasses import asdict
from unittest.mock import ANY, MagicMock, patch

import pytest
from tests.support.access_requests import REPO

from domain.access_control.configs import AccessControlConfigs
from domain.access_control.errors import CheckUnavailableError, RepoSettingsError
from domain.access_control.ticket_review import TicketReview
from domain.bots.models import BotConfig
from infra.db.access_requests import add_access_request
from service.access_control import submission
from service.access_control.submission import _Lookups, _principal_note, _read_lookups, _request_notes, _resolve_principal, _review_message, _to_verified


def test_verified_fields_are_accepted_by_add_access_request():
    verified = _to_verified({"filter_column": "c", "groups": ["g"]}, "T-1", "Users", "a@b.com", "A", "a@b.com")

    accepted = set(inspect.signature(add_access_request).parameters)

    assert set(asdict(verified)) <= accepted


def test_to_verified_defaults_missing_form_fields():
    verified = _to_verified({}, "T-1", "Users", "a@b.com", "A", "a@b.com")

    assert (verified.filter_column, verified.groups, verified.tags) == ("", [], [])


def test_resolve_principal_service_principal_not_found_is_expected_not_missing():
    assert _resolve_principal("a@b.com", "Service principals", None) == ("svc-a@b.com", "(created on approval)", False)


def test_resolve_principal_does_not_prefix_an_email_that_already_starts_with_svc():
    assert _resolve_principal("svc-a@b.com", "Service principals", None) == ("svc-a@b.com", "(created on approval)", False)


def test_the_principal_note_names_the_principal_without_doubling_the_prefix():
    assert _principal_note("svc-a@b.com", None) == "service principal `svc-a@b.com` will be created on approval"
    assert _principal_note("a@b.com", {"active": True}) == "service principal `svc-a@b.com` already exists"


def test_the_principal_note_names_the_principal_an_approval_will_change_even_when_it_has_a_legacy_name():
    legacy = {"active": False, "displayName": "svc-svc-a@b.com"}

    assert _principal_note("svc-a@b.com", legacy) == AccessControlConfigs.NOTE_SERVICE_PRINCIPAL_INACTIVE.format(name="svc-svc-a@b.com")


def test_resolve_principal_user_not_found_is_flagged_missing():
    assert _resolve_principal("a@b.com", "Users", None) == ("a@b.com", "(does not exist)", True)


def test_review_message_counts_sections_and_mentions_reviewers():
    message = _review_message("T-1", "U1", ["U2", "U3"], ["one", "two"])

    assert "2 sub-request(s) for ticket `T-1`" in message
    assert "<@U1>" in message
    assert message.endswith("Please help review: <@U2>, <@U3>")


def test_review_message_falls_back_to_data_team_without_reviewers():
    assert _review_message("T-1", "U1", [], ["one"]).endswith("Please help review: the data team")


NOTHING_FOUND = {"jane@example.com": [], "bob@example.com": []}
KNOWN = _Lookups(rules=[{"user_email": "Bob@Example.com"}], workspace_groups={"gpt-users"}, reviews=NOTHING_FOUND)


def notes_for(email="jane@example.com", principal_type="Service principals", principal=None, groups=(), lookups=KNOWN, **fields):
    values = {"filter_column": "location", "allowed_value": "Clinton", "scope_column": "company_key", "scope_value": "acme_com", **fields}
    verified = _to_verified({**values, "groups": list(groups)}, "T-1", principal_type, email, f"svc-{email}", email)
    return _request_notes(verified, principal, lookups)


def test_notes_say_a_service_principal_will_be_created_and_the_person_is_new():
    notes = notes_for(groups=["gpt-users"], lookups=_Lookups([], {"gpt-users"}, NOTHING_FOUND))

    assert notes == [
        "service principal `svc-jane@example.com` will be created on approval",
        "no access rule yet (the pull request will say New)",
        ":mag: the automated review found nothing unusual",
    ]


def test_notes_say_an_existing_principal_and_an_existing_rule():
    notes = notes_for("bob@example.com", principal={"id": "1"}, lookups=_Lookups(KNOWN.rules, None, NOTHING_FOUND))

    assert notes[:2] == [
        "service principal `svc-bob@example.com` already exists",
        "already has an access rule on the base branch (the pull request will say Existing)",
    ]
    assert notes[2:] == [":mag: the automated review found nothing unusual"]


def test_notes_flag_a_requested_group_the_workspace_lacks():
    notes = notes_for(groups=["gpt-users", "gpt-ghost"], lookups=_Lookups([], {"gpt-users"}, NOTHING_FOUND))

    assert notes[-1] == ":warning: group `gpt-ghost` does not exist in the workspace and will be skipped on approval"
    assert len(notes) == 4


def test_notes_for_a_user_request_have_no_service_principal_line():
    assert notes_for(principal_type="Users", lookups=_Lookups([], None, NOTHING_FOUND)) == [
        "no access rule yet (the pull request will say New)",
        ":mag: the automated review found nothing unusual",
    ]


def test_notes_say_could_not_check_when_a_lookup_failed():
    notes = notes_for(principal_type="Users", groups=["gpt-users"], lookups=_Lookups(None, None, None))

    assert notes == [
        "could not check whether the person already has an access rule",
        "could not check the request against the existing rules and the synced locations and tags",
        "could not check the requested groups",
    ]


def test_notes_warn_that_approving_will_reactivate_an_inactive_service_principal():
    notes = notes_for("bob@example.com", principal={"id": "1", "active": False})

    assert notes[0] == ":warning: service principal `svc-bob@example.com` exists but is inactive (for example after a cancel); approving will reactivate it"


def test_notes_say_could_not_check_for_a_person_the_model_did_not_review():
    notes = notes_for(lookups=_Lookups([], None, {"bob@example.com": []}))

    assert notes[-1] == "could not check the request against the existing rules and the synced locations and tags"
    assert ":mag: the automated review found nothing unusual" not in notes


def test_notes_carry_the_review_models_findings_for_that_person_only():
    reviews = {"jane@example.com": ["`Nowhere` is not a location of `acme_com`"], "bob@example.com": ["other"]}

    notes = notes_for(lookups=_Lookups([], None, reviews))

    assert notes[-1] == ":mag: `Nowhere` is not a location of `acme_com`"
    assert ":mag: other" not in notes


@pytest.fixture(autouse=True)
def repo_skill():
    """The `data-platform-repo` skill read through the bounded lookups; a test changes what the mock returns or raises."""
    with patch("service.access_control.submission.access_control_lookups.skill_body", autospec=True, return_value="config") as skill:
        yield skill


@pytest.fixture(autouse=True)
def repo_settings():
    """What parsing the skill gives; a test changes what the mock returns or raises."""
    with patch("service.access_control.submission.parse_repo_settings", autospec=True, return_value=REPO) as parse:
        yield parse


@pytest.fixture(autouse=True)
def reference_rows():
    """The synced locations and tags rows every lookup reads; a test changes what the mock returns or raises."""
    with patch("service.access_control.submission.access_control_lookups.form_reference_rows", autospec=True, return_value=([], [])) as rows:
        yield rows


@pytest.fixture(autouse=True)
def review():
    """The model's review of the requests; a test changes what the mock returns or raises."""
    with patch("service.access_control.submission.review_requests", autospec=True, side_effect=lambda fields, emails, *a: {e: [] for e in emails}) as mock:
        yield mock


def test_read_lookups_reads_the_rules_and_the_groups_with_the_note_timeout(reference_rows, review):
    with (
        patch("service.access_control.submission.access_control_lookups.base_rules_text", autospec=True, return_value="  - user_email: Bob@Example.com\n") as rules,
        patch("service.access_control.submission.access_control_lookups.workspace_group_names", autospec=True, return_value={"gpt-users"}) as groups,
    ):
        lookups = _read_lookups({"groups": ["gpt-users"]}, ["jane@example.com"], time.monotonic())

    rules.assert_called_once_with(REPO, AccessControlConfigs.NOTE_CHECK_TIMEOUT_SECONDS)
    groups.assert_called_once_with(AccessControlConfigs.NOTE_CHECK_TIMEOUT_SECONDS)
    reference_rows.assert_called_once_with(AccessControlConfigs.NOTE_CHECK_TIMEOUT_SECONDS)
    assert lookups.rules == [{"user_email": "Bob@Example.com"}]
    assert lookups.workspace_groups == {"gpt-users"}
    review.assert_called_once_with({"groups": ["gpt-users"]}, ["jane@example.com"], [{"user_email": "Bob@Example.com"}], [], [], ANY)
    assert lookups.reviews == {"jane@example.com": []}


def test_read_lookups_does_not_review_without_the_existing_rules(review):
    with (
        patch("service.access_control.submission.access_control_lookups.base_rules_text", autospec=True, side_effect=CheckUnavailableError("GitHub: down")),
    ):
        lookups = _read_lookups({}, ["jane@example.com"], time.monotonic())

    review.assert_not_called()
    assert lookups.reviews is None


def test_read_lookups_calls_nothing_once_the_shared_deadline_has_passed(review, repo_skill, reference_rows):
    with (
        patch("service.access_control.submission.access_control_lookups.base_rules_text", autospec=True) as rules,
        patch("service.access_control.submission.access_control_lookups.workspace_group_names", autospec=True) as groups,
    ):
        lookups = _read_lookups({"groups": ["gpt-users"]}, ["jane@example.com"], time.monotonic() - AccessControlConfigs.NOTE_LOOKUPS_DEADLINE_SECONDS)

    for call in (repo_skill, rules, groups, reference_rows, review):
        call.assert_not_called()
    assert lookups == _Lookups(None, None, None)


def test_read_lookups_gives_each_lookup_only_the_time_left_of_the_shared_deadline(review, repo_skill):
    started = time.monotonic() - (AccessControlConfigs.NOTE_LOOKUPS_DEADLINE_SECONDS - 6)
    with (
        patch("service.access_control.submission.access_control_lookups.base_rules_text", autospec=True, return_value="") as rules,
        patch("service.access_control.submission.access_control_lookups.workspace_group_names", autospec=True, return_value={"gpt-users"}) as groups,
    ):
        _read_lookups({"groups": ["gpt-users"]}, ["jane@example.com"], started)

    assert repo_skill.call_args.args[1] <= 6.0
    assert rules.call_args.args[1] <= 6.0
    assert groups.call_args.args[0] <= 6.0
    assert review.call_args.args[-1] == pytest.approx(started + AccessControlConfigs.NOTE_LOOKUPS_DEADLINE_SECONDS, abs=1)


def test_read_lookups_reads_the_repository_settings_through_the_bounded_lookup(repo_skill):
    repo_skill.side_effect = CheckUnavailableError("Supabase: OperationalError")
    with patch("service.access_control.submission.access_control_lookups.base_rules_text", autospec=True) as rules:
        lookups = _read_lookups({}, ["jane@example.com"], time.monotonic())

    rules.assert_not_called()
    assert lookups.rules is None


def test_read_lookups_leaves_the_review_unknown_when_the_model_fails(review):
    review.side_effect = CheckUnavailableError("review model: APITimeoutError")
    with (
        patch("service.access_control.submission.access_control_lookups.base_rules_text", autospec=True, return_value=""),
    ):
        lookups = _read_lookups({}, ["jane@example.com"], time.monotonic())

    assert (lookups.rules, lookups.reviews) == ([], None)


def test_read_lookups_leaves_the_rules_unknown_when_the_file_is_not_valid_yaml():
    with (
        patch("service.access_control.submission.access_control_lookups.base_rules_text", autospec=True, return_value="rules: [unclosed\n"),
    ):
        lookups = _read_lookups({}, ["jane@example.com"], time.monotonic())

    assert lookups.rules is None


def test_read_lookups_does_not_list_groups_when_none_are_requested():
    with (
        patch("service.access_control.submission.access_control_lookups.base_rules_text", autospec=True, return_value=""),
        patch("service.access_control.submission.access_control_lookups.workspace_group_names", autospec=True) as groups,
    ):
        lookups = _read_lookups({}, ["jane@example.com"], time.monotonic())

    groups.assert_not_called()
    assert (lookups.rules, lookups.workspace_groups) == ([], None)


def test_read_lookups_leaves_a_failed_lookup_empty_without_raising(reference_rows):
    reference_rows.side_effect = CheckUnavailableError("Supabase: down")
    with (
        patch("service.access_control.submission.access_control_lookups.base_rules_text", autospec=True, side_effect=CheckUnavailableError("GitHub: down")),
        patch("service.access_control.submission.access_control_lookups.workspace_group_names", autospec=True, side_effect=CheckUnavailableError("Databricks: slow")),
    ):
        lookups = _read_lookups({"groups": ["gpt-users"]}, ["jane@example.com"], time.monotonic())

    assert lookups == _Lookups(None, None, None)


def test_read_lookups_leaves_the_rules_empty_when_the_repository_settings_are_unusable(repo_settings):
    repo_settings.side_effect = RepoSettingsError("no block")
    with patch("service.access_control.submission.access_control_lookups.base_rules_text", autospec=True) as rules:
        lookups = _read_lookups({}, ["jane@example.com"], time.monotonic())

    rules.assert_not_called()
    assert lookups.rules is None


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
    assert "could not check the request against the existing rules and the synced locations and tags" in message


def test_a_submission_posts_the_review_findings_under_the_request(posted, review):
    bot, added, posts = posted
    review.side_effect = lambda fields, emails, *a: {e: ["`Clinton` is not a location of `acme_com`"] for e in emails}
    fields = {"ticket_id": "CENG-1689", "user_emails": "jane@example.com", "principal_type": "Service principals", "groups": []}

    submission.access_control_lookups.base_rules_text.side_effect = None
    submission.access_control_lookups.base_rules_text.return_value = ""
    submission.submit_data_access_request(bot, "C1", "1.0", "U1", "table_row_filter_access", ["U2"], fields)

    assert ":mag: `Clinton` is not a location of `acme_com`" in "\n".join(posts)


def test_ticket_lines_go_above_the_requests():
    message = _review_message("T-1", "U1", [], ["one"], ["Ticket: link"])

    assert message.index("Ticket: link") < message.index("one")


def test_each_request_is_posted_with_its_own_ticket_lines():
    ticket = TicketReview(["Ticket: link"], {"jane@example.com": ["jane-note"], "bob@example.com": ["bob-note"]})
    module = "service.access_control.submission"
    with (
        patch(f"{module}.get_access_request_category", autospec=True),
        patch(f"{module}.channel_authorized", autospec=True, return_value=True),
        patch(f"{module}._shared_lookups", autospec=True, return_value=("T-1", {}, _Lookups(None, None, None))),
        patch(f"{module}.review_ticket", autospec=True, return_value=ticket) as review,
        patch(f"{module}.add_access_request", autospec=True),
        patch(f"{module}.slack.post_message", autospec=True) as post,
        patch(f"{module}.record_thread_messages", autospec=True),
    ):
        bot = BotConfig(bot_id="bot-a", bot_token="t", signing_secret="s")
        fields = {"user_emails": "jane@example.com\nbob@example.com"}
        submission.submit_data_access_request(bot, "C1", "1.0", "U1", "row_filter", ["U2"], fields)

    message = "".join(call.args[1] for call in post.call_args_list)
    jane, bob = message.split("*Request 2 of 2*")
    assert review.call_args.args[:5] == (bot, "C1", "1.0", "U1", "T-1")
    assert "Ticket: link" in jane and "jane-note" in jane and "bob-note" not in jane
    assert "bob-note" in bob and "jane-note" not in bob
