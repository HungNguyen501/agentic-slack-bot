from contextlib import ExitStack
from dataclasses import asdict
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from tests.support.access_requests import REPO, access_request

from domain.access_control.errors import DecisionBusyError, RepoSettingsError, RuleNotRemovableError
from domain.bots.models import BotConfig
from service.access_control import cancel

BOT = MagicMock(spec=BotConfig, bot_id="data-nerd")
ID = "11111111-1111-4111-8111-111111111111"
OTHER = "22222222-2222-4222-8222-222222222222"


@pytest.fixture(name="world")
def world_fixture():
    """Every outside call of the cancel use case, stubbed; the request is an approved, provisioned one whose pull request is open."""
    names = {
        "get_request": "get_access_request",
        "on_ticket": "list_approved_access_requests",
        "same_email": "list_approved_for_principal",
        "other_provisioned": "other_request_provisioned",
        "lock": "decision_lock",
        "mark_cancelled": "cancel_access_request",
        "settings": "data_platform_repo.repo_settings",
        "pr_state": "data_platform_repo.pull_request_state",
        "other_open_pr": "data_platform_repo.other_open_pull_request",
        "remove_rule": "data_platform_repo.remove_rule",
        "discard_branch": "data_platform_repo.discard_branch",
        "refresh": "data_platform_repo.refresh_pull_request",
        "base_emails": "data_platform_repo.base_rule_emails",
        "granted": "data_platform_repo.granted_by_others",
        "rule_in_merged": "data_platform_repo.rule_in_merged_pull_request",
        "deactivate": "service_principals.deactivate_service_principal",
        "remember_inactive": "service_principals.remember_inactive",
        "list_principals": "service_principals.list_service_principals",
    }
    with ExitStack() as stack:
        mocks = {key: stack.enter_context(patch(f"service.access_control.cancel.{target}", autospec=True)) for key, target in names.items()}
        w = SimpleNamespace(**mocks)
        w.get_request.return_value = access_request()
        w.on_ticket.return_value = [access_request()]
        w.same_email.return_value = []
        w.other_provisioned.return_value = False
        w.mark_cancelled.return_value = True
        w.settings.return_value = REPO
        w.pr_state.return_value = "open"
        w.other_open_pr.return_value = None
        w.remove_rule.return_value = True
        w.base_emails.return_value = set()
        w.granted.return_value = False
        w.rule_in_merged.return_value = False
        w.list_principals.return_value = []
        yield w


def writes(w):
    """The mocks that change something outside."""
    return [w.remove_rule, w.discard_branch, w.refresh, w.deactivate, w.mark_cancelled]


def test_the_preview_says_what_would_happen_and_changes_nothing(world):
    reply = cancel.preview_cancel(BOT, "1.0", "UREV", ID)

    assert f"Reply `confirm cancel {ID}`" in reply
    assert "close pull request" in reply
    assert "take what it added off the ticket's branch" in reply
    assert "deactivate service principal `svc-jane@example.com`" in reply
    assert not any(m.called for m in writes(world))


@pytest.mark.parametrize("action", [cancel.preview_cancel, cancel.confirm_cancel])
@pytest.mark.parametrize(
    "request_row, user, expected",
    [
        (None, "UREV", "No request found"),
        (access_request(status="pending"), "UREV", "still pending"),
        (access_request(status="rejected"), "UREV", "already rejected"),
        (access_request(status="cancelled"), "UREV", "already cancelled"),
        (access_request(), "UOTHER", "not listed as a reviewer"),
    ],
    ids=["unknown", "pending", "rejected", "cancelled", "not-a-reviewer"],
)
def test_a_cancel_that_is_not_allowed_says_why_and_changes_nothing(world, action, request_row, user, expected):
    world.get_request.return_value = request_row

    assert expected in action(BOT, "1.0", user, ID)
    assert not any(m.called for m in writes(world))


@pytest.mark.parametrize("action", [cancel.preview_cancel, cancel.confirm_cancel])
def test_a_merged_pull_request_is_refused_because_the_change_is_live(world, action):
    world.pr_state.return_value = "merged"
    world.rule_in_merged.return_value = True

    reply = action(BOT, "1.0", "UREV", ID)

    assert "already merged" in reply
    assert "pull/287" in reply
    assert not any(m.called for m in writes(world))


@pytest.mark.parametrize("action", [cancel.preview_cancel, cancel.confirm_cancel])
def test_a_cancel_is_refused_when_another_pull_request_is_open_on_the_ticket_branch(world, action):
    world.pr_state.return_value = "closed"
    world.other_open_pr.return_value = "https://github.com/100xteam-ai/data-platform/pull/290"

    reply = action(BOT, "1.0", "UREV", ID)

    assert "pull/290" in reply and "pull/287" in reply
    world.other_open_pr.assert_called_once_with(REPO, "CENG-1689", 287)
    assert not any(m.called for m in writes(world))


def test_a_merged_pull_request_that_does_not_hold_the_rule_lets_an_interrupted_cancel_finish(world):
    world.pr_state.return_value = "merged"
    world.rule_in_merged.return_value = False

    reply = cancel.confirm_cancel(BOT, "1.0", "UREV", ID)
    world.rule_in_merged.assert_called_once()
    assert world.rule_in_merged.call_args.args[:2] == (REPO, 287)

    world.remove_rule.assert_not_called()
    world.discard_branch.assert_not_called()
    world.refresh.assert_not_called()
    world.deactivate.assert_called_once_with("sp-1")
    world.mark_cancelled.assert_called_once_with(ID, "UREV")
    assert "already merged, and what it merged does not hold this rule" in reply


def test_the_preview_of_a_merged_pull_request_that_does_not_hold_the_rule_changes_nothing(world):
    world.pr_state.return_value = "merged"
    world.rule_in_merged.return_value = False

    reply = cancel.preview_cancel(BOT, "1.0", "UREV", ID)

    assert "nothing to take back" in reply
    assert not any(m.called for m in writes(world))


def test_the_only_request_on_a_ticket_removes_its_rule_deactivates_its_principal_closes_the_pull_request_and_is_marked_cancelled(world):
    reply = cancel.confirm_cancel(BOT, "1.0", "UREV", ID)

    world.remove_rule.assert_called_once()
    assert world.remove_rule.call_args.args[:2] == (REPO, "CENG-1689")
    assert world.remove_rule.call_args.args[2].user_email == "jane@example.com"
    assert world.remove_rule.call_args.args[3] == []
    world.deactivate.assert_called_once_with("sp-1")
    world.remember_inactive.assert_called_once_with("jane@example.com")
    world.discard_branch.assert_called_once_with(REPO, "CENG-1689", 287, close_pull_request=True)
    world.refresh.assert_not_called()
    world.mark_cancelled.assert_called_once_with(ID, "UREV")
    assert reply.startswith(f"Request `{ID}` cancelled by <@UREV>.")


def test_a_second_approved_request_on_the_ticket_keeps_the_pull_request_and_refreshes_its_text(world):
    other = access_request(id=OTHER, user_email="bob@example.com", display_name="svc-bob@example.com")
    world.on_ticket.return_value = [access_request(), other]

    cancel.confirm_cancel(BOT, "1.0", "UREV", ID)

    world.discard_branch.assert_not_called()
    world.refresh.assert_called_once()
    repo, ticket, pr_number, _snapshot, email, title, body = world.refresh.call_args.args
    assert repo == REPO
    assert (ticket, pr_number, email) == ("CENG-1689", 287, "jane@example.com")
    assert "bob@example.com" in body
    assert "jane@example.com" not in body
    world.mark_cancelled.assert_called_once_with(ID, "UREV")


def test_requests_of_an_earlier_merged_pull_request_on_the_ticket_do_not_keep_this_pull_request_open(world):
    earlier = access_request(
        id=OTHER, user_email="bob@example.com", display_name="svc-bob@example.com", pr_url="https://github.com/100xteam-ai/vireox-data-platform/pull/100"
    )
    world.on_ticket.return_value = [access_request(), earlier]

    reply = cancel.confirm_cancel(BOT, "1.0", "UREV", ID)

    world.discard_branch.assert_called_once_with(REPO, "CENG-1689", 287, close_pull_request=True)
    world.refresh.assert_not_called()
    assert world.remove_rule.call_args.args[3] == []
    assert "close pull request" in reply


def test_the_preview_ignores_requests_of_an_earlier_merged_pull_request_on_the_ticket(world):
    earlier = access_request(id=OTHER, user_email="bob@example.com", pr_url="https://github.com/100xteam-ai/vireox-data-platform/pull/100")
    world.on_ticket.return_value = [access_request(), earlier]

    assert "close pull request" in cancel.preview_cancel(BOT, "1.0", "UREV", ID)


def test_a_pull_request_that_stays_open_is_refreshed_after_the_principal_is_deactivated_so_its_snapshot_shows_it_inactive(world):
    world.on_ticket.return_value = [access_request(), access_request(id=OTHER, user_email="bob@example.com", display_name="svc-bob@example.com")]
    order = []
    world.pr_state.side_effect = lambda *a: order.append("read") or "open"
    world.deactivate.side_effect = lambda *a: order.append("deactivate")
    world.list_principals.side_effect = lambda: order.append("snapshot") or []
    world.refresh.side_effect = lambda *a: order.append("refresh")

    cancel.confirm_cancel(BOT, "1.0", "UREV", ID)

    assert order == ["read", "read", "deactivate", "snapshot", "refresh"]


def test_a_pull_request_closed_by_hand_loses_its_rule_and_gets_its_leftover_branch_deleted(world):
    world.pr_state.return_value = "closed"

    cancel.confirm_cancel(BOT, "1.0", "UREV", ID)

    world.remove_rule.assert_called_once()
    world.discard_branch.assert_called_once_with(REPO, "CENG-1689", 287, close_pull_request=False)
    world.deactivate.assert_called_once_with("sp-1")
    world.mark_cancelled.assert_called_once_with(ID, "UREV")


@pytest.mark.parametrize(
    "row, same_email, reason",
    [
        (access_request(service_principal_provisioned=False), [], "did not create or reactivate it"),
        (access_request(), [access_request(id=OTHER, ticket_id="CENG-1")], OTHER),
    ],
    ids=["not-provisioned-or-approved-before-cancel-existed", "another-approved-request-needs-it"],
)
def test_a_principal_that_is_not_ours_to_deactivate_stays_active_and_the_reply_says_why(world, row, same_email, reason):
    world.get_request.return_value = row
    world.same_email.return_value = same_email

    reply = cancel.confirm_cancel(BOT, "1.0", "UREV", ID)

    world.deactivate.assert_not_called()
    assert reason in reply
    world.mark_cancelled.assert_called_once()


def test_a_cancel_that_loses_the_race_says_it_was_already_cancelled(world):
    world.mark_cancelled.return_value = False

    assert cancel.confirm_cancel(BOT, "1.0", "UREV", ID) == f"Request `{ID}` was already cancelled."


def test_a_failure_part_way_leaves_the_request_approved_and_confirming_again_finishes(world):
    world.deactivate.side_effect = RuntimeError("databricks down")

    with pytest.raises(RuntimeError):
        cancel.confirm_cancel(BOT, "1.0", "UREV", ID)

    world.mark_cancelled.assert_not_called()

    world.deactivate.side_effect = None
    world.remove_rule.return_value = False  # the first attempt already removed it

    reply = cancel.confirm_cancel(BOT, "1.0", "UREV", ID)

    assert "cancelled by <@UREV>" in reply
    world.mark_cancelled.assert_called_once_with(ID, "UREV")


def test_a_request_without_a_recorded_pull_request_touches_nothing_on_github(world):
    world.get_request.return_value = access_request(pr_url=None)

    cancel.confirm_cancel(BOT, "1.0", "UREV", ID)

    world.pr_state.assert_not_called()
    world.remove_rule.assert_not_called()
    world.discard_branch.assert_not_called()
    world.refresh.assert_not_called()
    world.mark_cancelled.assert_called_once()


def test_is_request_of_thread_asks_for_the_request_in_that_thread(world):
    assert cancel.is_request_of_thread(BOT, "1.0", ID) is True

    world.get_request.assert_called_once_with("data-nerd", ID, "1.0")
    world.get_request.return_value = None
    assert cancel.is_request_of_thread(BOT, "1.0", OTHER) is False


@pytest.mark.parametrize("action", [cancel.preview_cancel, cancel.confirm_cancel])
def test_unusable_repository_settings_refuse_a_cancel_before_anything_is_read_from_or_written_to_github(world, action):
    world.settings.side_effect = RepoSettingsError("the `data-platform-repo` skill has no ```config block")

    reply = action(BOT, "1.0", "UREV", ID)

    assert "can't read the data platform repository settings" in reply
    assert "no ```config block" in reply
    world.pr_state.assert_not_called()
    assert not any(m.called for m in writes(world))


def test_a_rule_that_another_approved_request_shares_is_left_in_place_and_the_pull_request_is_refreshed(world):
    twin = access_request(id=OTHER)
    world.on_ticket.return_value = [access_request(), twin]
    world.granted.return_value = True

    reply = cancel.confirm_cancel(BOT, "1.0", "UREV", ID)

    assert [v.user_email for v in world.granted.call_args.args[2]] == ["jane@example.com"]
    world.remove_rule.assert_called_once()  # it only checks the branch: there is nothing to take off
    world.refresh.assert_called_once()
    assert "leave its rule in place" in reply
    world.mark_cancelled.assert_called_once_with(ID, "UREV")


def test_what_the_base_branch_already_grants_is_left_in_place(world):
    world.granted.return_value = True

    reply = cancel.confirm_cancel(BOT, "1.0", "UREV", ID)

    assert "also granted by the base branch" in reply
    world.mark_cancelled.assert_called_once_with(ID, "UREV")


def test_the_preview_says_when_the_rule_stays(world):
    world.granted.return_value = True

    assert "leave its rule in place" in cancel.preview_cancel(BOT, "1.0", "UREV", ID)


def test_the_rule_comes_off_the_retained_branch_of_a_pull_request_closed_by_hand_while_others_share_it(world):
    world.pr_state.return_value = "closed"
    world.on_ticket.return_value = [access_request(), access_request(id=OTHER, user_email="bob@example.com", display_name="svc-bob@example.com")]

    cancel.confirm_cancel(BOT, "1.0", "UREV", ID)

    world.remove_rule.assert_called_once()
    world.discard_branch.assert_not_called()
    world.refresh.assert_not_called()
    world.mark_cancelled.assert_called_once_with(ID, "UREV")


def test_a_rule_that_is_still_there_in_another_form_refuses_the_cancel_before_anything_else_changes(world):
    world.remove_rule.side_effect = RuleNotRemovableError("edited")

    reply = cancel.confirm_cancel(BOT, "1.0", "UREV", ID)

    assert "can't be taken off the branch" in reply
    world.deactivate.assert_not_called()
    world.discard_branch.assert_not_called()
    world.mark_cancelled.assert_not_called()


def test_a_merge_after_the_check_that_carried_the_rule_stops_the_cancel_before_the_principal_is_deactivated(world):
    world.pr_state.side_effect = ["open", "merged"]
    world.rule_in_merged.return_value = True  # merged before the rule came off the branch

    reply = cancel.confirm_cancel(BOT, "1.0", "UREV", ID)

    assert "already merged" in reply
    world.deactivate.assert_not_called()
    world.mark_cancelled.assert_not_called()


def test_a_merge_after_the_rule_came_off_the_branch_deploys_nothing_of_it_so_the_cancel_finishes(world):
    world.pr_state.side_effect = ["open", "merged"]
    world.rule_in_merged.return_value = False

    reply = cancel.confirm_cancel(BOT, "1.0", "UREV", ID)

    world.rule_in_merged.assert_called_once()
    assert world.rule_in_merged.call_args.args[:2] == (REPO, 287)
    world.deactivate.assert_called_once_with("sp-1")
    world.refresh.assert_not_called()
    world.mark_cancelled.assert_called_once_with(ID, "UREV")
    assert "Request `" in reply and "cancelled" in reply


def test_the_merged_result_is_not_judged_by_the_base_branch_the_skill_names_now(world):
    world.pr_state.return_value = "merged"
    world.rule_in_merged.return_value = True
    world.granted.return_value = False  # the skill's base branch changed, or the live rule was edited after the merge

    reply = cancel.confirm_cancel(BOT, "1.0", "UREV", ID)

    assert "already merged" in reply
    world.deactivate.assert_not_called()
    world.mark_cancelled.assert_not_called()


@pytest.mark.parametrize("action", [cancel.preview_cancel, cancel.confirm_cancel])
@pytest.mark.parametrize(
    "stored",
    [
        {"name": "data-platform", "base_branch": "main", "rules_path": "configs/rules.yaml", "service_principals_path": "configs/principals.yaml"},
        {"name": "data-platform", "base_branch": "trunk", "rules_path": "other/rules.yaml", "service_principals_path": "configs/principals.yaml"},
    ],
    ids=["other-base-branch", "other-rules-path-in-the-same-repository"],
)
def test_settings_that_differ_from_the_ones_the_approval_used_refuse_the_cancel_before_anything_is_read_or_changed(world, action, stored):
    world.get_request.return_value = access_request(repo_settings=stored)

    reply = action(BOT, "1.0", "UREV", ID)

    assert "names another repository, branch or files than the approval" in reply
    world.pr_state.assert_not_called()
    assert not any(m.called for m in writes(world))


def test_a_request_approved_under_the_same_settings_can_be_cancelled(world):
    world.get_request.return_value = access_request(repo_settings=asdict(REPO))

    reply = cancel.confirm_cancel(BOT, "1.0", "UREV", ID)

    assert "cancelled by <@UREV>" in reply


@pytest.mark.parametrize("action", [cancel.preview_cancel, cancel.confirm_cancel])
def test_a_request_whose_approval_settings_were_never_recorded_is_refused_before_anything_is_read_or_changed(world, action):
    world.get_request.return_value = access_request(repo_settings=None)

    reply = action(BOT, "1.0", "UREV", ID)

    assert "were not recorded" in reply
    world.pr_state.assert_not_called()
    assert not any(m.called for m in writes(world))


def test_a_closed_pull_request_that_was_reopened_and_merged_during_the_cancel_stops_it_before_the_principal_is_deactivated(world):
    world.pr_state.side_effect = ["closed", "merged"]
    world.rule_in_merged.return_value = True  # the merge carried a rule: the removal found nothing to take off the branch

    reply = cancel.confirm_cancel(BOT, "1.0", "UREV", ID)

    world.remove_rule.assert_called_once()
    assert "already merged" in reply
    world.deactivate.assert_not_called()
    world.mark_cancelled.assert_not_called()


def test_the_pull_request_is_closed_before_its_state_is_read_for_the_last_time_and_the_principal_is_deactivated_after(world):
    order = []
    world.discard_branch.side_effect = lambda *a, **k: order.append("close")
    world.pr_state.side_effect = lambda *a: order.append("read") or "open"
    world.deactivate.side_effect = lambda *a: order.append("deactivate")

    cancel.confirm_cancel(BOT, "1.0", "UREV", ID)

    assert order == ["read", "close", "read", "deactivate"]


def test_a_merge_between_the_last_read_and_the_close_of_a_kept_rule_stops_the_cancel_before_the_principal_is_deactivated(world):
    world.granted.return_value = True  # the rule stays, so a merge would deploy it
    world.pr_state.side_effect = ["open", "merged"]
    world.rule_in_merged.return_value = True

    reply = cancel.confirm_cancel(BOT, "1.0", "UREV", ID)

    world.remove_rule.assert_called_once()
    assert "already merged" in reply
    world.deactivate.assert_not_called()
    world.mark_cancelled.assert_not_called()


def test_a_kept_rule_is_checked_on_the_branch_and_an_unexplained_rule_refuses_the_cancel_before_anything_changes(world):
    world.granted.return_value = True
    world.remove_rule.side_effect = RuleNotRemovableError("edited")

    reply = cancel.confirm_cancel(BOT, "1.0", "UREV", ID)

    assert "can't be taken off the branch" in reply
    world.deactivate.assert_not_called()
    world.discard_branch.assert_not_called()
    world.refresh.assert_not_called()
    world.mark_cancelled.assert_not_called()


def test_the_branch_is_checked_against_what_the_other_requests_on_the_pull_request_asked_for(world):
    other = access_request(id="22222222-2222-4222-8222-222222222222", user_email="jane@example.com", tags=["extra"])
    world.on_ticket.return_value = [access_request(), other]

    cancel.confirm_cancel(BOT, "1.0", "UREV", ID)

    assert world.remove_rule.call_args.args[:2] == (REPO, "CENG-1689")
    assert world.remove_rule.call_args.args[2].user_email == "jane@example.com"
    assert [v.tags for v in world.remove_rule.call_args.args[3]] == [["extra"]]


def test_a_pull_request_of_another_repository_than_the_settings_names_is_refused_without_reading_it(world):
    world.get_request.return_value = access_request(pr_url="https://github.com/100xteam-ai/vireox-data-platform/pull/287")

    reply = cancel.confirm_cancel(BOT, "1.0", "UREV", ID)

    assert "is not in `data-platform`" in reply
    world.pr_state.assert_not_called()
    assert not any(m.called for m in writes(world))


@pytest.mark.parametrize(
    "unrelated",
    [
        access_request(id=OTHER, ticket_id="CENG-1", principal_type="Users", service_principal_id=None, service_principal_provisioned=False),
        access_request(id=OTHER, ticket_id="CENG-1", service_principal_id="sp-old", service_principal_provisioned=False),
    ],
    ids=["request-for-a-user", "request-for-a-replaced-principal"],
)
def test_an_approved_request_that_does_not_use_this_principal_does_not_keep_it_active(world, unrelated):
    world.same_email.return_value = [unrelated]

    cancel.confirm_cancel(BOT, "1.0", "UREV", ID)

    world.deactivate.assert_called_once_with("sp-1")


def test_a_request_for_another_email_that_names_the_same_principal_keeps_it_active(world):
    # `jane@example.com` and `svc-jane@example.com` are both the principal `svc-jane@example.com`.
    world.get_request.return_value = access_request(user_email="jane@example.com", service_principal_id="sp-1", service_principal_provisioned=True)
    world.same_email.return_value = [
        access_request(id=OTHER, ticket_id="CENG-1", user_email="svc-jane@example.com", service_principal_id="sp-1", service_principal_provisioned=False)
    ]

    reply = cancel.confirm_cancel(BOT, "1.0", "UREV", ID)

    world.same_email.assert_called_with("jane@example.com", ID, "sp-1")
    world.deactivate.assert_not_called()
    assert OTHER in reply


def test_an_approved_service_principal_request_with_no_recorded_id_is_kept_as_a_dependent(world):
    world.same_email.return_value = [access_request(id=OTHER, ticket_id="CENG-1", service_principal_id=None)]

    reply = cancel.confirm_cancel(BOT, "1.0", "UREV", ID)

    world.deactivate.assert_not_called()
    assert OTHER in reply


def test_a_principal_another_request_for_the_same_email_created_is_deactivated_when_the_last_approved_request_is_cancelled(world):
    world.get_request.return_value = access_request(service_principal_provisioned=False)
    world.other_provisioned.return_value = True

    reply = cancel.confirm_cancel(BOT, "1.0", "UREV", ID)

    world.other_provisioned.assert_called_once_with(ID, "sp-1")
    world.deactivate.assert_called_once_with("sp-1")
    assert "created or reactivated it for a request for this email" in reply


def test_a_request_with_no_recorded_principal_does_not_ask_whether_another_request_made_one(world):
    world.get_request.return_value = access_request(service_principal_provisioned=False, service_principal_id=None)

    cancel.confirm_cancel(BOT, "1.0", "UREV", ID)

    world.other_provisioned.assert_not_called()
    world.deactivate.assert_not_called()


def test_a_principal_no_request_of_the_bot_ever_made_stays_active_whatever_the_order_of_cancels(world):
    world.get_request.return_value = access_request(service_principal_provisioned=False)
    world.other_provisioned.return_value = False

    cancel.confirm_cancel(BOT, "1.0", "UREV", ID)

    world.deactivate.assert_not_called()


def test_a_cancel_waits_for_nobody_and_refuses_when_another_decision_holds_the_ticket_or_the_email(world):
    world.lock.side_effect = DecisionBusyError("access_ticket:CENG-1689")

    reply = cancel.confirm_cancel(BOT, "1.0", "UREV", ID)

    world.lock.assert_called_once_with("CENG-1689", "jane@example.com")
    assert "Another approval or cancel for ticket `CENG-1689` or for `jane@example.com` is running" in reply
    assert not any(m.called for m in writes(world))
    world.pr_state.assert_not_called()


def test_the_preview_takes_no_lock(world):
    cancel.preview_cancel(BOT, "1.0", "UREV", ID)

    world.lock.assert_not_called()
