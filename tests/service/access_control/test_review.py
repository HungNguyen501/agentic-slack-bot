from dataclasses import asdict
from datetime import UTC, datetime
from unittest.mock import MagicMock, patch

import httpx
import pytest
from tests.support.access_requests import REPO, access_request

from domain.access_control.configs import AccessControlConfigs
from domain.access_control.errors import (
    CheckUnavailableError,
    CredentialStoreError,
    DecisionBusyError,
    GroupRollbackError,
    NothingToChangeError,
    PullRequestBaseError,
    RepoSettingsError,
)
from domain.bots.models import BotConfig
from service.access_control import review

BOT = MagicMock(spec=BotConfig, bot_id="data-nerd")


def test_unusable_repository_settings_refuse_the_approval_before_a_service_principal_is_created(world):
    world.settings.side_effect = RepoSettingsError("the `data-platform-repo` skill has no ```config block")

    reply = review._approve(BOT, access_request(status="pending"), "UREV")

    assert "can't read the data platform repository settings" in reply
    world.find_or_create.assert_not_called()
    world.mark_provisioned.assert_not_called()
    world.add_to_groups.assert_not_called()
    world.open_pr.assert_not_called()
    world.set_status.assert_not_called()


def test_an_open_pull_request_on_another_base_branch_refuses_the_approval_before_a_service_principal_is_created(world):
    world.check_open_pr.side_effect = PullRequestBaseError("https://github.com/100xteam-ai/data-platform/pull/3", "main")

    reply = review._approve(BOT, access_request(status="pending", ticket_id="CENG-1689"), "UREV")

    assert "targets `main`" in reply
    assert "names `trunk` as the base branch now" in reply
    world.find_or_create.assert_not_called()
    world.open_pr.assert_not_called()
    world.set_status.assert_not_called()


MERGED_ON_OLD_BASE = access_request(
    id="22222222-2222-4222-8222-222222222222", ticket_id="CENG-1689", repo_settings={**asdict(REPO), "base_branch": "main"}
)


def test_a_branch_kept_after_a_merge_on_another_base_branch_refuses_the_approval_before_anything_is_written(world):
    world.approved_on_ticket.return_value = [MERGED_ON_OLD_BASE]
    world.pr_merged.return_value = True  # exempt from the settings conflict, which is why the branch has to be looked at
    world.check_open_pr.return_value = None

    reply = review._approve(BOT, access_request(status="pending", ticket_id="CENG-1689"), "UREV")

    assert "against the base branch `main`" in reply
    assert "now name `trunk`" in reply
    world.find_or_create.assert_not_called()
    world.open_pr.assert_not_called()
    world.set_status.assert_not_called()


def test_a_branch_made_again_under_the_new_base_after_the_documented_recovery_is_not_refused_for_the_old_base_of_older_requests(world):
    # Approved on main (pull request 5, merged), the branch deleted as the refusal said, then approved and merged on trunk (pull request 8).
    older = access_request(id="r-old", pr_url="https://github.com/100xteam-ai/data-platform/pull/5", repo_settings={**asdict(REPO), "base_branch": "main"})
    newer = access_request(id="r-new", pr_url="https://github.com/100xteam-ai/data-platform/pull/8", repo_settings=asdict(REPO))
    world.approved_on_ticket.return_value = [newer, older]
    world.pr_merged.return_value = True
    world.check_open_pr.return_value = None

    review._approve(BOT, access_request(status="pending", ticket_id="CENG-1689"), "UREV")

    world.open_pr.assert_called_once()


def test_the_latest_pull_request_decides_which_base_branch_the_kept_branch_was_built_on(world):
    older = access_request(id="r-old", pr_url="https://github.com/100xteam-ai/data-platform/pull/5", repo_settings=asdict(REPO))
    newer = access_request(
        id="r-new", pr_url="https://github.com/100xteam-ai/data-platform/pull/8", repo_settings={**asdict(REPO), "base_branch": "main"}
    )
    world.approved_on_ticket.return_value = [older, newer]
    world.pr_merged.return_value = True
    world.check_open_pr.return_value = None

    reply = review._approve(BOT, access_request(status="pending", ticket_id="CENG-1689"), "UREV")

    assert "against the base branch `main`" in reply
    world.open_pr.assert_not_called()


def test_requests_on_a_pull_request_closed_with_its_deleted_branch_refuse_the_approval_instead_of_being_repointed_at_a_pull_request_without_their_rules(world):
    world.approved_on_ticket.return_value = [access_request(id="r-lost", pr_url=CLOSED_PR)]
    world.check_open_pr.return_value = None
    world.closed_urls.return_value = [CLOSED_PR]
    world.branch_exists.return_value = False

    reply = review._approve(BOT, access_request(status="pending", ticket_id="CENG-1689"), "UREV")

    assert "`r-lost`" in reply
    assert "ticket's branch is gone" in reply
    world.find_or_create.assert_not_called()
    world.open_pr.assert_not_called()
    world.replace_urls.assert_not_called()


@pytest.mark.parametrize("branch_exists, open_pr", [(False, None), (True, ("https://github.com/o/r/pull/9", 9))], ids=["branch-deleted", "open-pull-request"])
def test_a_merged_pull_request_on_another_base_branch_blocks_nothing_when_there_is_no_branch_to_reuse_or_an_open_pull_request_covers_it(
    world, branch_exists, open_pr
):
    world.approved_on_ticket.return_value = [MERGED_ON_OLD_BASE]
    world.pr_merged.return_value = True
    world.check_open_pr.return_value = open_pr
    world.branch_exists.return_value = branch_exists

    review._approve(BOT, access_request(status="pending", ticket_id="CENG-1689"), "UREV")

    world.open_pr.assert_called_once()


OLD = {"name": "data-platform", "base_branch": "main", "rules_path": "configs/old-rules.yaml", "service_principals_path": "configs/principals.yaml"}


@pytest.mark.parametrize("earlier", [OLD, None], ids=["other-settings", "settings-never-recorded"])
def test_an_earlier_request_on_the_ticket_approved_under_other_settings_refuses_the_approval_before_anything_is_created(world, earlier):
    world.approved_on_ticket.return_value = [access_request(id="r-old", repo_settings=earlier)]

    reply = review._approve(BOT, access_request(status="pending", ticket_id="CENG-1689"), "UREV")

    assert "`r-old`" in reply
    assert "approved under other `data-platform-repo` settings" in reply
    world.find_or_create.assert_not_called()
    world.open_pr.assert_not_called()
    world.replace_urls.assert_not_called()
    world.set_status.assert_not_called()


def test_a_closed_pull_request_replaced_after_a_settings_change_is_refused_too_instead_of_repointing_requests_that_would_then_refuse_to_cancel(world):
    world.approved_on_ticket.return_value = [access_request(id="r-old", pr_url=CLOSED_PR, repo_settings=OLD)]
    world.closed_urls.return_value = [CLOSED_PR]

    reply = review._approve(BOT, access_request(status="pending", ticket_id="CENG-1689"), "UREV")

    assert "approved under other" in reply
    world.open_pr.assert_not_called()
    world.replace_urls.assert_not_called()


def test_an_earlier_request_whose_pull_request_is_merged_does_not_stop_a_later_approval_under_new_settings(world):
    world.approved_on_ticket.return_value = [access_request(id="r-old", pr_url=MERGED_PR, repo_settings=OLD)]
    world.pr_merged.return_value = True

    reply = review._approve(BOT, access_request(status="pending", ticket_id="CENG-1689"), "UREV")

    world.pr_merged.assert_called_once_with(OLD, MERGED_PR)
    assert "approved by <@UREV>" in reply


def test_earlier_requests_under_the_same_settings_are_not_looked_up_on_github(world):
    world.approved_on_ticket.return_value = [access_request(id="r-same", repo_settings=asdict(REPO))]

    review._approve(BOT, access_request(status="pending", ticket_id="CENG-1689"), "UREV")

    world.pr_merged.assert_not_called()


def test_reactivating_a_principal_tells_the_reviewer_which_groups_it_kept_from_earlier_requests(world):
    def reactivate(email, before_change):
        before_change()
        return {
            "displayName": "svc-jane@example.com", "applicationId": "app-1", "id": "sp-1",
            "groups": [{"display": "gpt-users"}, {"display": "group-a"}],
        }  # fmt: skip

    world.find_or_create.side_effect = reactivate

    reply = review._approve(BOT, access_request(status="pending", groups=["gpt-users"]), "UREV")

    assert ":warning:" in reply
    assert "`group-a`" in reply
    assert "`gpt-users`" not in reply


def test_a_reactivated_principal_with_only_the_requested_groups_adds_no_warning(world):
    def reactivate(email, before_change):
        before_change()
        return {"displayName": "svc-jane@example.com", "applicationId": "app-1", "id": "sp-1", "groups": [{"display": "gpt-users"}]}

    world.find_or_create.side_effect = reactivate

    reply = review._approve(BOT, access_request(status="pending", groups=["gpt-users"]), "UREV")

    assert ":warning:" not in reply


def test_the_retry_that_finishes_an_approval_which_reactivated_the_principal_still_warns_about_the_groups_it_kept(world):
    # The first attempt reactivated sp-1 (flag and id recorded) and failed in the pull request; the retry finds it already active.
    world.find_or_create.return_value = {
        "displayName": "svc-jane@example.com", "applicationId": "app-1", "id": "sp-1", "groups": [{"display": "group-a"}],
    }  # fmt: skip
    row = access_request(status="pending", service_principal_provisioned=True, service_principal_id="sp-1", groups=["gpt-users"])

    reply = review._approve(BOT, row, "UREV")

    assert "`group-a`" in reply
    world.record_principal.assert_not_called()
    world.clear_flag.assert_not_called()


def test_a_principal_that_was_already_active_adds_no_group_warning_even_with_other_groups(world):
    world.find_or_create.return_value = {
        "displayName": "svc-jane@example.com", "applicationId": "app-1", "id": "sp-1", "groups": [{"display": "group-a"}],
    }  # fmt: skip

    row = access_request(status="pending", groups=["gpt-users"], service_principal_provisioned=False, service_principal_id=None)

    reply = review._approve(BOT, row, "UREV")

    assert ":warning:" not in reply


def test_an_approval_opens_the_pull_request_with_the_settings_and_names_the_repository_in_its_reply(world):
    reply = review._approve(BOT, access_request(status="pending"), "UREV")

    world.base_emails.assert_called_once_with(REPO)
    assert world.open_pr.call_args.args[0] == REPO
    assert "data-platform's CI/CD" in reply
    world.set_status.assert_called_once()


def test_an_approval_hands_the_whole_request_to_the_rules_upsert(world):
    review._approve(BOT, access_request(status="pending", groups=["g1"], tags=["t1", "t2"]), "UREV")

    verified = world.open_pr.call_args.args[2]
    assert (verified.user_email, verified.groups, verified.tags) == ("jane@example.com", ["g1"], ["t1", "t2"])


def test_an_unreadable_base_branch_refuses_the_approval_before_a_service_principal_is_created(world):
    world.base_emails.side_effect = httpx.ConnectTimeout("github is down")

    with pytest.raises(httpx.ConnectTimeout):
        review._approve(BOT, access_request(status="pending"), "UREV")

    world.find_or_create.assert_not_called()
    world.mark_provisioned.assert_not_called()
    world.open_pr.assert_not_called()
    world.set_status.assert_not_called()


NEW_PR = "https://github.com/100xteam-ai/data-platform/pull/9"
CLOSED_PR = "https://github.com/100xteam-ai/data-platform/pull/3"
MERGED_PR = "https://github.com/100xteam-ai/data-platform/pull/4"


def test_requests_naming_a_pull_request_found_closed_follow_the_ticket_to_the_new_one(world):
    world.approved_on_ticket.return_value = [access_request(id="r-old", pr_url=CLOSED_PR), access_request(id="r-merged", pr_url=MERGED_PR)]
    world.closed_urls.return_value = [CLOSED_PR]

    review._approve(BOT, access_request(status="pending", ticket_id="CENG-1689"), "UREV")

    assert world.closed_urls.call_args.args == (REPO, {CLOSED_PR, MERGED_PR})
    world.replace_urls.assert_called_once_with("CENG-1689", [CLOSED_PR], NEW_PR)


def test_requests_whose_pull_request_was_merged_keep_it_when_a_later_approval_opens_a_new_one(world):
    world.approved_on_ticket.return_value = [access_request(id="r-merged", pr_url=MERGED_PR)]
    world.closed_urls.return_value = []

    review._approve(BOT, access_request(status="pending", ticket_id="CENG-1689"), "UREV")

    world.replace_urls.assert_not_called()


def test_requests_already_naming_the_open_pull_request_are_not_repointed(world):
    world.approved_on_ticket.return_value = [access_request(id="r-same", pr_url=NEW_PR)]
    world.closed_urls.return_value = [NEW_PR]  # whatever GitHub says, a request already on the pull request being used has nothing to repoint

    review._approve(BOT, access_request(status="pending", ticket_id="CENG-1689"), "UREV")

    world.replace_urls.assert_not_called()


def test_a_github_failure_while_comparing_the_earlier_pull_requests_leaves_nothing_published_or_recorded(world):
    world.approved_on_ticket.return_value = [access_request(id="r-old", pr_url=CLOSED_PR)]
    world.closed_urls.side_effect = httpx.HTTPError("503")

    with pytest.raises(httpx.HTTPError):
        review._approve(BOT, access_request(status="pending", ticket_id="CENG-1689"), "UREV")

    world.find_or_create.assert_not_called()
    world.mark_provisioned.assert_not_called()
    world.open_pr.assert_not_called()
    world.replace_urls.assert_not_called()
    world.set_status.assert_not_called()


def test_the_earlier_requests_are_repointed_before_the_approval_is_recorded(world):
    world.approved_on_ticket.return_value = [access_request(id="r-old", pr_url=CLOSED_PR)]
    world.closed_urls.return_value = [CLOSED_PR]
    order = []
    world.replace_urls.side_effect = lambda *a: order.append("repoint")
    world.set_status.side_effect = lambda *a, **k: order.append("approved")

    review._approve(BOT, access_request(status="pending", ticket_id="CENG-1689"), "UREV")

    assert order == ["repoint", "approved"]


def _body_of_the_opened_pull_request(world):
    return world.open_pr.call_args.args[5]


def test_the_pull_request_text_covers_the_requests_on_the_open_pull_request_and_not_those_of_an_earlier_merged_one(world):
    world.approved_on_ticket.return_value = [
        access_request(id="r-open", user_email="bob@example.com", display_name="svc-bob@example.com", pr_url=NEW_PR),
        access_request(id="r-merged", user_email="carol@example.com", display_name="svc-carol@example.com", pr_url=MERGED_PR),
    ]
    world.check_open_pr.return_value = (NEW_PR, 9)

    review._approve(BOT, access_request(status="pending", ticket_id="CENG-1689"), "UREV")

    body = _body_of_the_opened_pull_request(world)
    assert "bob@example.com" in body
    assert "jane@example.com" in body
    assert "carol@example.com" not in body


def test_the_pull_request_text_covers_the_requests_of_a_closed_pull_request_it_replaces(world):
    world.approved_on_ticket.return_value = [
        access_request(id="r-closed", user_email="bob@example.com", display_name="svc-bob@example.com", pr_url=CLOSED_PR),
        access_request(id="r-merged", user_email="carol@example.com", display_name="svc-carol@example.com", pr_url=MERGED_PR),
    ]
    world.check_open_pr.return_value = None
    world.closed_urls.return_value = [CLOSED_PR]

    review._approve(BOT, access_request(status="pending", ticket_id="CENG-1689"), "UREV")

    body = _body_of_the_opened_pull_request(world)
    assert "bob@example.com" in body
    assert "carol@example.com" not in body


def test_a_ticket_branch_without_the_rules_file_refuses_the_approval_before_a_service_principal_is_created(world):
    world.branch_lacks_rules.return_value = True

    reply = review._approve(BOT, access_request(status="pending"), "UREV")

    assert "exists without `configs/rules.yaml`" in reply
    world.find_or_create.assert_not_called()
    world.mark_provisioned.assert_not_called()
    world.add_to_groups.assert_not_called()
    world.open_pr.assert_not_called()


def test_the_pull_requests_are_compared_before_the_request_is_marked_approved(world):
    order = []
    world.closed_urls.side_effect = lambda *a: order.append("compare") or []
    world.set_status.side_effect = lambda *a, **k: order.append("approved")

    review._approve(BOT, access_request(status="pending"), "UREV")

    assert order == ["compare", "approved"]


def test_the_principal_this_approval_made_is_recorded_by_id_right_after_the_change(world):
    def change(email, before_change):
        before_change()
        return {"displayName": "svc-jane@example.com", "applicationId": "app-1", "id": "sp-new"}

    world.find_or_create.side_effect = change

    review._approve(BOT, access_request(status="pending"), "UREV")

    world.mark_provisioned.assert_called_once()
    world.record_principal.assert_called_once_with("11111111-1111-4111-8111-111111111111", "sp-new")


def test_a_retry_that_finds_a_replacement_principal_does_not_keep_the_flag_of_the_one_it_made_before(world):
    # The first attempt made sp-1 (flag and id recorded) and failed; an administrator replaced it, so the retry finds sp-1's replacement.
    row = access_request(status="pending", service_principal_provisioned=True, service_principal_id="sp-1")
    world.find_or_create.return_value = {"displayName": "svc-jane@example.com", "applicationId": "app-2", "id": "sp-2"}

    review._approve(BOT, row, "UREV")

    world.clear_flag.assert_called_once_with(row.id)
    assert world.set_status.call_args.kwargs["service_principal_id"] == "sp-2"


def test_a_retry_that_finds_the_principal_it_made_before_keeps_the_flag(world):
    row = access_request(status="pending", service_principal_provisioned=True, service_principal_id="sp-1")

    review._approve(BOT, row, "UREV")

    world.clear_flag.assert_not_called()


def test_a_retry_whose_earlier_attempt_never_recorded_a_principal_id_does_not_claim_the_principal_and_tells_the_reviewer(world):
    # The flag is written before the Databricks call: the call may have failed without changing anything and an administrator made the principal
    # since, so a marked request with no recorded id proves nothing about the principal the retry finds.
    row = access_request(status="pending", service_principal_provisioned=True, service_principal_id=None)

    reply = review._approve(BOT, row, "UREV")

    world.clear_flag.assert_called_once_with(row.id)
    world.record_principal.assert_not_called()
    assert "will not count the principal as its own" in reply
    assert world.set_status.call_args.kwargs["service_principal_id"] == "sp-1"


def test_the_unknown_ownership_note_comes_with_the_groups_the_principal_kept(world):
    world.find_or_create.return_value = {
        "displayName": "svc-jane@example.com", "applicationId": "app-1", "id": "sp-1", "groups": [{"display": "group-a"}],
    }  # fmt: skip
    row = access_request(status="pending", service_principal_provisioned=True, service_principal_id=None, groups=["gpt-users"])

    reply = review._approve(BOT, row, "UREV")

    assert "will not count the principal as its own" in reply
    assert "`group-a`" in reply


def test_a_first_approval_that_found_an_active_principal_has_no_flag_to_clear(world):
    review._approve(BOT, access_request(status="pending", service_principal_provisioned=False, service_principal_id=None), "UREV")

    world.clear_flag.assert_not_called()


def test_the_approval_records_the_repository_settings_it_used(world):
    review._approve(BOT, access_request(status="pending"), "UREV")

    assert world.set_status.call_args.kwargs["repo_settings"] == asdict(REPO)


def test_a_principal_that_was_already_active_is_not_recorded_as_made_by_this_approval(world):
    review._approve(BOT, access_request(status="pending"), "UREV")

    world.mark_provisioned.assert_not_called()
    world.record_principal.assert_not_called()


def test_an_approval_runs_under_the_lock_of_its_ticket_and_email(world):
    world.get_request.return_value = access_request(status="pending", expires_at=datetime(2099, 1, 1, tzinfo=UTC))

    reply = review.handle_review_decision(BOT, "C1", "1.0", "UREV", "approve", "11111111-1111-4111-8111-111111111111")

    world.lock.assert_called_once_with("CENG-1689", "jane@example.com")
    assert reply.startswith("Request `11111111-1111-4111-8111-111111111111` approved")


def test_an_approval_refuses_instead_of_waiting_when_another_decision_holds_the_ticket_or_the_email(world):
    world.get_request.return_value = access_request(status="pending", expires_at=datetime(2099, 1, 1, tzinfo=UTC))
    world.lock.side_effect = DecisionBusyError("access_ticket:CENG-1689")

    reply = review.handle_review_decision(BOT, "C1", "1.0", "UREV", "approve", "11111111-1111-4111-8111-111111111111")

    assert "Another approval or cancel for ticket `CENG-1689` or for `jane@example.com` is running" in reply
    world.find_or_create.assert_not_called()
    world.open_pr.assert_not_called()


def test_the_principal_is_recorded_as_made_by_this_request_before_it_is_changed(world):
    world.get_request.return_value = access_request(status="pending", expires_at=datetime(2099, 1, 1, tzinfo=UTC))

    review.handle_review_decision(BOT, "C1", "1.0", "UREV", "approve", "11111111-1111-4111-8111-111111111111")

    before_change = world.find_or_create.call_args.kwargs["before_change"]
    before_change()
    world.mark_provisioned.assert_called_once_with("11111111-1111-4111-8111-111111111111")


REQUEST_ID = "11111111-1111-4111-8111-111111111111"
OPEN = datetime(2099, 1, 1, tzinfo=UTC)


def test_a_rejection_runs_under_the_lock_too(world):
    world.get_request.return_value = access_request(status="pending", expires_at=OPEN)

    reply = review.handle_review_decision(BOT, "C1", "1.0", "UREV", "reject", REQUEST_ID)

    world.lock.assert_called_once_with("CENG-1689", "jane@example.com")
    world.set_status.assert_called_once_with(REQUEST_ID, "rejected")
    assert reply == f"Request `{REQUEST_ID}` rejected by <@UREV>."


def test_a_rejection_is_refused_while_an_approval_of_the_same_ticket_runs(world):
    world.get_request.return_value = access_request(status="pending", expires_at=OPEN)
    world.lock.side_effect = DecisionBusyError("access_ticket:CENG-1689")

    reply = review.handle_review_decision(BOT, "C1", "1.0", "UREV", "reject", REQUEST_ID)

    assert "is running" in reply
    world.set_status.assert_not_called()


def test_a_request_decided_while_this_one_waited_for_the_lock_is_not_decided_again(world):
    world.get_request.side_effect = [access_request(status="pending", expires_at=OPEN), access_request(status="approved", expires_at=OPEN)]

    reply = review.handle_review_decision(BOT, "C1", "1.0", "UREV", "approve", REQUEST_ID)

    assert "has already been approved" in reply
    world.find_or_create.assert_not_called()
    world.open_pr.assert_not_called()


def test_a_rejection_after_an_approval_that_finished_in_between_changes_nothing(world):
    world.get_request.side_effect = [access_request(status="pending", expires_at=OPEN), access_request(status="approved", expires_at=OPEN)]

    reply = review.handle_review_decision(BOT, "C1", "1.0", "UREV", "reject", REQUEST_ID)

    assert "has already been approved" in reply
    world.set_status.assert_not_called()


def test_a_user_who_is_no_reviewer_does_not_take_the_lock(world):
    world.get_request.return_value = access_request(status="pending", expires_at=OPEN)

    reply = review.handle_review_decision(BOT, "C1", "1.0", "UOTHER", "approve", REQUEST_ID)

    assert reply == "You are not listed as a reviewer for this request."
    world.lock.assert_not_called()


def test_the_credentials_are_stored_after_the_principal_is_resolved_and_before_the_pull_request_is_opened(world):
    order = []
    sp = {"displayName": "svc-jane@example.com", "applicationId": "app-1", "id": "sp-1"}
    world.find_or_create.side_effect = lambda email, before_change: order.append("resolve") or sp
    world.store_credentials.side_effect = lambda *a: order.append("credentials")
    world.open_pr.side_effect = lambda *a, **k: order.append("pull-request") or "https://github.com/100xteam-ai/data-platform/pull/9"

    review._approve(BOT, access_request(status="pending"), "UREV")

    assert order == ["resolve", "credentials", "pull-request"]
    world.store_credentials.assert_called_once_with("jane@example.com", "sp-1", "svc-jane@example.com", "app-1", False)


def test_a_principal_the_approval_created_is_told_to_the_credentials_step_as_changed_now(world):
    def change(email, before_change):
        before_change()
        return {"displayName": "svc-jane@example.com", "applicationId": "app-1", "id": "sp-new"}

    world.find_or_create.side_effect = change

    review._approve(BOT, access_request(status="pending"), "UREV")

    assert world.store_credentials.call_args.args[4] is True


def test_credentials_that_could_not_be_stored_leave_the_request_pending_and_open_no_pull_request(world):
    world.store_credentials.side_effect = CredentialStoreError("HTTP 403, PERMISSION_DENIED")

    reply = review._approve(BOT, access_request(status="pending"), "UREV")

    assert "service-principal-credentials" in reply
    assert "HTTP 403, PERMISSION_DENIED" in reply
    assert "still pending" in reply
    world.open_pr.assert_not_called()
    world.set_status.assert_not_called()


def test_an_approval_for_a_user_stores_no_credentials(world):
    with patch("service.access_control.review.principals.find_user_by_email", autospec=True, return_value={"userName": "jane@example.com"}):
        review._approve(BOT, access_request(status="pending", principal_type="Users"), "UREV")

    world.store_credentials.assert_not_called()


def test_the_groups_are_added_only_after_the_credentials_are_stored(world):
    order = []
    world.store_credentials.side_effect = lambda *a: order.append("credentials")
    world.add_to_groups.side_effect = lambda *a: order.append("groups")

    review._approve(BOT, access_request(status="pending"), "UREV")

    assert order == ["credentials", "groups"]
    world.deactivate.assert_not_called()


def test_credentials_that_could_not_be_stored_deactivate_again_a_principal_the_attempt_reactivated_and_add_no_groups(world):
    def reactivate(email, before_change):
        before_change()
        return {"displayName": "svc-jane@example.com", "applicationId": "app-1", "id": "sp-1", "active": True, "groups": []}

    world.find_or_create.side_effect = reactivate
    world.store_credentials.side_effect = CredentialStoreError("HTTP 403, PERMISSION_DENIED")

    reply = review._approve(BOT, access_request(status="pending"), "UREV")

    assert "still pending" in reply
    world.deactivate.assert_called_once_with("sp-1")
    world.remember_inactive.assert_called_once_with("jane@example.com")
    world.add_to_groups.assert_not_called()
    world.open_pr.assert_not_called()


def test_credentials_that_could_not_be_stored_leave_alone_a_principal_the_attempt_did_not_change(world):
    world.store_credentials.side_effect = CredentialStoreError("HTTP 403, PERMISSION_DENIED")

    review._approve(BOT, access_request(status="pending", service_principal_provisioned=False, service_principal_id=None), "UREV")

    world.deactivate.assert_not_called()
    world.add_to_groups.assert_not_called()


def test_a_retry_of_a_request_that_made_the_principal_deactivates_it_again_when_the_storage_fails_again(world):
    # The first attempt reactivated sp-1 (flag and id recorded) and its cleanup failed, so the retry finds the principal active.
    row = access_request(status="pending", service_principal_provisioned=True, service_principal_id="sp-1")
    world.store_credentials.side_effect = CredentialStoreError("HTTP 403, PERMISSION_DENIED")

    review._approve(BOT, row, "UREV")

    world.deactivate.assert_called_once_with("sp-1")


def test_any_other_failure_of_the_storage_deactivates_the_principal_the_attempt_changed_and_is_not_swallowed(world):
    def reactivate(email, before_change):
        before_change()
        return {"displayName": "svc-jane@example.com", "applicationId": "app-1", "id": "sp-1", "active": True, "groups": []}

    world.find_or_create.side_effect = reactivate
    world.store_credentials.side_effect = RuntimeError("unexpected")

    with pytest.raises(RuntimeError):
        review._approve(BOT, access_request(status="pending"), "UREV")

    world.deactivate.assert_called_once_with("sp-1")
    world.add_to_groups.assert_not_called()


def reactivating(world, **extra):
    def reactivate(email, before_change):
        before_change()
        return {"displayName": "svc-jane@example.com", "applicationId": "app-1", "id": "sp-1", "active": True, "groups": [], **extra}

    world.find_or_create.side_effect = reactivate
    world.store_credentials.side_effect = CredentialStoreError("HTTP 403, PERMISSION_DENIED")


def test_a_failed_deactivation_after_a_refused_write_is_told_to_the_reviewer_and_not_raised(world):
    reactivating(world)
    world.deactivate.side_effect = RuntimeError("databricks down")

    reply = review._approve(BOT, access_request(status="pending"), "UREV")

    assert "service-principal-credentials" in reply
    assert "`svc-jane@example.com` may still be active" in reply
    world.remember_inactive.assert_not_called()


def test_a_failed_deactivation_after_another_failure_does_not_hide_that_failure(world):
    reactivating(world)
    world.store_credentials.side_effect = ValueError("the original failure")
    world.deactivate.side_effect = RuntimeError("databricks down")

    with pytest.raises(ValueError, match="the original failure"):
        review._approve(BOT, access_request(status="pending"), "UREV")


def test_a_principal_another_approved_request_uses_is_not_deactivated_after_a_failed_write(world):
    reactivating(world)
    world.approved_by_email.return_value = [access_request(id="other", status="approved", service_principal_id="sp-1")]

    reply = review._approve(BOT, access_request(status="pending"), "UREV")

    world.deactivate.assert_not_called()
    assert "may still be active" not in reply


def test_the_approved_requests_of_other_emails_are_looked_up_by_the_principal_the_failed_approval_made(world):
    reactivating(world)
    world.approved_by_email.return_value = [access_request(id="other", status="approved", user_email="svc-jane@example.com", service_principal_id="sp-1")]

    review._approve(BOT, access_request(status="pending", user_email="jane@example.com"), "UREV")

    world.approved_by_email.assert_called_with("jane@example.com", "11111111-1111-4111-8111-111111111111", "sp-1")
    world.deactivate.assert_not_called()


def test_a_base_rule_the_bot_cannot_read_refuses_the_approval_before_a_service_principal_is_created(world):
    world.preflight_rules_problem.return_value = AccessControlConfigs.APPROVE_RULES_UNREADABLE

    reply = review._approve(BOT, access_request(status="pending"), "UREV")

    assert "not a list of texts" in reply
    world.find_or_create.assert_not_called()
    world.open_pr.assert_not_called()
    world.set_status.assert_not_called()


def test_an_approval_that_would_change_nothing_is_refused_and_the_request_stays_pending(world):
    world.open_pr.side_effect = NothingToChangeError("CENG-1")

    reply = review._approve(BOT, access_request(status="pending"), "UREV")

    assert "nothing to put in a pull request" in reply
    assert "still pending" in reply
    world.set_status.assert_not_called()


def test_an_approval_whose_rule_an_earlier_attempt_published_and_merged_is_recorded_and_keeps_the_principal(world):
    world.open_pr.side_effect = NothingToChangeError("CENG-1")
    world.merged_publication.return_value = "https://github.com/o/r/pull/7"

    reply = review._approve(BOT, access_request(status="pending", service_principal_provisioned=True), "UREV")

    world.deactivate.assert_not_called()
    assert world.set_status.call_args.kwargs["pr_url"] == "https://github.com/o/r/pull/7"
    assert "already published" in reply and "pull/7" in reply


def test_a_failed_merged_publication_lookup_propagates_and_takes_nothing_back(world):
    world.open_pr.side_effect = NothingToChangeError("CENG-1")
    world.merged_publication.side_effect = httpx.ReadTimeout("github slow")

    with pytest.raises(httpx.ReadTimeout):
        review._approve(BOT, access_request(status="pending", service_principal_provisioned=True), "UREV")

    world.deactivate.assert_not_called()
    world.remove_from_groups.assert_not_called()
    world.set_status.assert_not_called()


@pytest.mark.parametrize("provisioned", [True, False], ids=["owned-principal", "principal-already-set-up"])
def test_a_merged_publication_is_recorded_whether_or_not_the_request_owns_its_principal(world, provisioned):
    world.open_pr.side_effect = NothingToChangeError("CENG-1")
    world.merged_publication.return_value = "https://github.com/o/r/pull/7"

    reply = review._approve(BOT, access_request(status="pending", service_principal_provisioned=provisioned), "UREV")

    world.deactivate.assert_not_called()
    assert world.set_status.call_args.kwargs["pr_url"] == "https://github.com/o/r/pull/7"
    assert "pull/7" in reply


def test_a_request_for_a_user_is_recorded_against_the_merged_pull_request_that_published_it(world):
    world.open_pr.side_effect = NothingToChangeError("CENG-1")
    world.merged_publication.return_value = "https://github.com/o/r/pull/7"

    with patch("service.access_control.review.principals.find_user_by_email", autospec=True, return_value={"userName": "jane@example.com"}):
        review._approve(BOT, access_request(status="pending", principal_type="Users", user_email="jane@example.com"), "UREV")

    assert world.set_status.call_args.kwargs["pr_url"] == "https://github.com/o/r/pull/7"


def test_the_refusal_to_open_an_empty_pull_request_says_the_principal_stays_when_one_was_already_set_up(world):
    world.open_pr.side_effect = NothingToChangeError("CENG-1")

    reply = review._approve(BOT, access_request(status="pending", service_principal_provisioned=False), "UREV")

    assert "service principal and its groups are set up" in reply
    world.deactivate.assert_not_called()


def test_the_refusal_to_open_an_empty_pull_request_deactivates_a_principal_this_attempt_reactivated(world):
    def reactivate(email, before_change):
        before_change()
        return {"displayName": "svc-jane@example.com", "applicationId": "app-1", "id": "sp-1", "active": True, "groups": []}

    world.find_or_create.side_effect = reactivate
    world.open_pr.side_effect = NothingToChangeError("CENG-1")

    reply = review._approve(BOT, access_request(status="pending"), "UREV")

    world.deactivate.assert_called_once_with("sp-1")
    world.set_status.assert_not_called()
    assert "deactivated again" in reply
    assert "service principal and its groups are set up" not in reply


def test_the_refusal_to_open_an_empty_pull_request_warns_when_the_reactivated_principal_could_not_be_deactivated(world):
    def reactivate(email, before_change):
        before_change()
        return {"displayName": "svc-jane@example.com", "applicationId": "app-1", "id": "sp-1", "active": True, "groups": []}

    world.find_or_create.side_effect = reactivate
    world.open_pr.side_effect = NothingToChangeError("CENG-1")
    world.deactivate.side_effect = httpx.ReadTimeout("databricks slow")

    reply = review._approve(BOT, access_request(status="pending"), "UREV")

    assert "may still be active" in reply


def test_a_request_for_a_user_among_the_approved_ones_does_not_stop_the_deactivation(world):
    reactivating(world)
    world.approved_by_email.return_value = [access_request(id="other", status="approved", principal_type="Users", service_principal_id=None)]

    review._approve(BOT, access_request(status="pending"), "UREV")

    world.deactivate.assert_called_once_with("sp-1")


def test_a_group_update_that_fails_after_the_credentials_are_stored_deactivates_the_owned_principal_and_opens_no_pull_request(world):
    def reactivate(email, before_change):
        before_change()
        return {"displayName": "svc-jane@example.com", "applicationId": "app-1", "id": "sp-1", "active": True, "groups": []}

    world.find_or_create.side_effect = reactivate
    world.add_to_groups.side_effect = httpx.ReadTimeout("databricks slow")

    with pytest.raises(httpx.ReadTimeout):
        review._approve(BOT, access_request(status="pending"), "UREV")

    world.store_credentials.assert_called_once()
    world.deactivate.assert_called_once_with("sp-1")
    world.open_pr.assert_not_called()
    world.set_status.assert_not_called()


def test_a_kept_branch_is_brought_up_to_the_base_branch_before_its_rules_are_checked_when_no_pull_request_is_open(world):
    order = []
    world.check_open_pr.return_value = None
    world.refresh_branch.side_effect = lambda *a: order.append("refresh")
    world.preflight_rules_problem.side_effect = lambda *a: order.append("check")

    review._approve(BOT, access_request(status="pending"), "UREV")

    assert order == ["refresh", "check"]
    assert world.refresh_branch.call_args.args[1] == access_request().ticket_id


def test_the_branch_is_left_alone_while_a_pull_request_is_open(world):
    world.check_open_pr.return_value = ("https://github.com/o/r/pull/9", 9)

    review._approve(BOT, access_request(status="pending"), "UREV")

    world.refresh_branch.assert_not_called()


def test_the_refusal_to_open_an_empty_pull_request_says_when_another_request_keeps_the_reactivated_principal_active(world):
    def reactivate(email, before_change):
        before_change()
        return {"displayName": "svc-jane@example.com", "applicationId": "app-1", "id": "sp-1", "active": True, "groups": []}

    world.find_or_create.side_effect = reactivate
    world.open_pr.side_effect = NothingToChangeError("CENG-1")
    world.approved_by_email.return_value = [access_request(status="approved", id="22222222-2222-4222-8222-222222222222")]

    reply = review._approve(BOT, access_request(status="pending"), "UREV")

    world.deactivate.assert_not_called()
    assert "stays active" in reply
    assert "deactivated again" not in reply


def test_a_file_no_rule_can_be_added_to_refuses_the_approval_before_a_service_principal_is_created(world):
    world.preflight_rules_problem.return_value = AccessControlConfigs.APPROVE_RULES_NOT_EDITABLE

    reply = review._approve(BOT, access_request(status="pending"), "UREV")

    assert "not in a shape a rule can be added to" in reply
    world.find_or_create.assert_not_called()


def test_a_rules_file_that_cannot_be_edited_at_publication_deactivates_the_principal_this_attempt_made_and_leaves_the_request_pending(world):
    def reactivate(email, before_change):
        before_change()
        return {"displayName": "svc-jane@example.com", "applicationId": "app-1", "id": "sp-1", "active": True, "groups": []}

    world.find_or_create.side_effect = reactivate
    world.open_pr.side_effect = CheckUnavailableError("no list to add to")

    reply = review._approve(BOT, access_request(status="pending"), "UREV")

    world.deactivate.assert_called_once_with("sp-1")
    world.set_status.assert_not_called()
    assert "not in a shape a rule can be added to" in reply
    assert "deactivated again" in reply


def _principal_with_another_identity(world, made_now=True):
    def find(email, before_change):
        if made_now:
            before_change()
        return {"displayName": "svc-legacy", "applicationId": "app-9", "id": "sp-1", "active": True, "groups": []}

    world.find_or_create.side_effect = find


def test_the_rule_is_checked_again_under_the_identity_the_principal_resolved_to_before_credentials_and_groups(world):
    _principal_with_another_identity(world)
    world.resolved_problem.return_value = AccessControlConfigs.APPROVE_RULES_NOT_EDITABLE

    reply = review._approve(BOT, access_request(status="pending"), "UREV")

    checked = world.resolved_problem.call_args.args[1]
    assert (checked.display_name, checked.principal) == ("svc-legacy", "app-9")
    assert "not in a shape a rule can be added to" in reply
    assert "deactivated again" in reply
    world.deactivate.assert_called_once_with("sp-1")
    world.store_credentials.assert_not_called()
    world.add_to_groups.assert_not_called()
    world.open_pr.assert_not_called()


def test_a_principal_that_was_already_set_up_keeps_its_state_when_the_resolved_identity_cannot_be_written(world):
    _principal_with_another_identity(world, made_now=False)
    world.resolved_problem.return_value = AccessControlConfigs.APPROVE_RULES_NOT_EDITABLE

    reply = review._approve(BOT, access_request(status="pending", service_principal_provisioned=False), "UREV")

    assert "not in a shape a rule can be added to" in reply
    world.deactivate.assert_not_called()
    world.store_credentials.assert_not_called()
    world.add_to_groups.assert_not_called()


def test_the_rule_is_checked_under_the_resolved_identity_even_when_it_is_the_one_the_form_stored(world):
    review._approve(BOT, access_request(status="pending"), "UREV")

    assert world.preflight_rules_problem.call_count == 1
    assert world.resolved_problem.call_count == 1


def test_a_github_failure_while_checking_the_resolved_identity_deactivates_the_principal_this_attempt_made_and_still_propagates(world):
    _principal_with_another_identity(world)
    world.resolved_problem.side_effect = httpx.ConnectError("down")

    with pytest.raises(httpx.ConnectError):
        review._approve(BOT, access_request(status="pending"), "UREV")

    world.deactivate.assert_called_once_with("sp-1")
    world.store_credentials.assert_not_called()
    world.add_to_groups.assert_not_called()


def test_a_rules_file_that_cannot_be_edited_at_publication_takes_back_the_groups_this_attempt_added_and_no_others(world):
    world.add_to_groups.return_value = {"gpt-users": "g-1"}
    world.open_pr.side_effect = CheckUnavailableError("no list to add to")

    reply = review._approve(BOT, access_request(status="pending", service_principal_provisioned=False), "UREV")

    world.remove_from_groups.assert_called_once_with("sp-1", {"gpt-users": "g-1"})
    world.deactivate.assert_not_called()
    world.set_status.assert_not_called()
    assert "were taken off again" in reply
    assert "`gpt-users`" in reply


def test_groups_the_bot_cannot_take_off_after_a_publication_refusal_are_named_in_the_reply(world):
    world.add_to_groups.return_value = {"gpt-users": "g-1", "other": "g-2"}
    world.remove_from_groups.return_value = ["other"]
    world.open_pr.side_effect = CheckUnavailableError("no list to add to")

    reply = review._approve(BOT, access_request(status="pending", service_principal_provisioned=False), "UREV")

    assert "still a member of `other`" in reply
    assert "were taken off again" not in reply


def test_groups_still_granted_after_a_failed_publication_are_logged_because_the_failure_goes_on_to_rq_without_a_reply(world, caplog):
    world.add_to_groups.return_value = {"gpt-users": "g-1", "other": "g-2"}
    world.remove_from_groups.return_value = ["other"]
    world.open_pr.side_effect = RuntimeError("github down")
    row = access_request(status="pending", service_principal_provisioned=False)

    with pytest.raises(RuntimeError):
        review._approve(BOT, row, "UREV")

    assert f"request {row.id}" in caplog.text
    assert "sp-1" in caplog.text
    assert "still granted other" in caplog.text


def test_no_group_is_taken_off_when_this_attempt_added_none(world):
    world.open_pr.side_effect = CheckUnavailableError("no list to add to")

    review._approve(BOT, access_request(status="pending", service_principal_provisioned=False), "UREV")

    world.remove_from_groups.assert_not_called()


def test_the_refusal_to_open_an_empty_pull_request_takes_back_the_groups_added_when_another_request_keeps_the_principal_active(world):
    def reactivate(email, before_change):
        before_change()
        return {"displayName": "svc-jane@example.com", "applicationId": "app-1", "id": "sp-1", "active": True, "groups": []}

    world.find_or_create.side_effect = reactivate
    world.add_to_groups.return_value = {"gpt-users": "g-1"}
    world.open_pr.side_effect = NothingToChangeError("CENG-1")
    world.approved_by_email.return_value = [access_request(status="approved", id="22222222-2222-4222-8222-222222222222")]

    reply = review._approve(BOT, access_request(status="pending"), "UREV")

    world.deactivate.assert_not_called()
    world.remove_from_groups.assert_called_once_with("sp-1", {"gpt-users": "g-1"})
    assert "stays active" in reply
    assert "were taken off again" in reply


def test_the_refusal_to_open_an_empty_pull_request_keeps_the_groups_of_a_principal_the_request_does_not_own(world):
    world.add_to_groups.return_value = {"gpt-users": "g-1"}
    world.open_pr.side_effect = NothingToChangeError("CENG-1")

    reply = review._approve(BOT, access_request(status="pending", service_principal_provisioned=False), "UREV")

    world.remove_from_groups.assert_not_called()
    assert "service principal and its groups are set up" in reply


def test_groups_that_could_not_be_taken_off_after_a_failed_grant_refuse_the_approval_and_name_them(world):
    world.add_to_groups.side_effect = GroupRollbackError(["a"])

    reply = review._approve(BOT, access_request(status="pending", service_principal_provisioned=False), "UREV")

    assert "could not take it out of `a`" in reply
    world.open_pr.assert_not_called()
    world.set_status.assert_not_called()


def test_a_failure_before_the_pull_request_is_open_takes_back_what_this_attempt_made_usable_and_still_propagates(world):
    _principal_with_another_identity(world)
    world.add_to_groups.return_value = {"gpt-users": "g-1"}
    world.list_principals.side_effect = httpx.ReadTimeout("databricks slow")

    with pytest.raises(httpx.ReadTimeout):
        review._approve(BOT, access_request(status="pending"), "UREV")

    world.remove_from_groups.assert_called_once_with("sp-1", {"gpt-users": "g-1"})
    world.deactivate.assert_called_once_with("sp-1")
    world.set_status.assert_not_called()


def test_a_retry_that_fails_after_an_earlier_attempt_published_the_rule_keeps_the_principal_and_groups(world, caplog):
    # Attempt one opened the pull request and failed to record it; on the retry the principals listing fails.
    _principal_with_another_identity(world)
    world.add_to_groups.return_value = {"gpt-users": "g-1"}
    world.list_principals.side_effect = httpx.ReadTimeout("databricks slow")
    world.published.return_value = True

    with pytest.raises(httpx.ReadTimeout):
        review._approve(BOT, access_request(status="pending"), "UREV")

    world.remove_from_groups.assert_not_called()
    world.deactivate.assert_not_called()
    world.set_status.assert_not_called()
    assert "its principal and groups are kept" in caplog.text


def test_a_failed_check_for_a_published_rule_keeps_the_principal_and_groups_since_the_rule_may_be_live(world, caplog):
    _principal_with_another_identity(world)
    world.add_to_groups.return_value = {"gpt-users": "g-1"}
    world.list_principals.side_effect = httpx.ReadTimeout("databricks slow")
    world.published.side_effect = httpx.ConnectError("github down")

    with pytest.raises(httpx.ReadTimeout):
        review._approve(BOT, access_request(status="pending"), "UREV")

    world.remove_from_groups.assert_not_called()
    world.deactivate.assert_not_called()
    assert "could not be checked" in caplog.text


def test_a_retry_that_fails_after_the_published_pull_request_was_merged_keeps_the_principal_and_groups(world):
    _principal_with_another_identity(world)
    world.add_to_groups.return_value = {"gpt-users": "g-1"}
    world.list_principals.side_effect = httpx.ReadTimeout("databricks slow")
    world.merged_publication.return_value = "https://github.com/o/r/pull/7"

    with pytest.raises(httpx.ReadTimeout):
        review._approve(BOT, access_request(status="pending"), "UREV")

    world.remove_from_groups.assert_not_called()
    world.deactivate.assert_not_called()


def test_a_retry_whose_credential_store_fails_keeps_the_principal_of_a_published_rule(world):
    world.store_credentials.side_effect = httpx.ReadTimeout("databricks slow")
    world.published.return_value = True

    with pytest.raises(httpx.ReadTimeout):
        review._approve(BOT, access_request(status="pending"), "UREV")

    world.deactivate.assert_not_called()


def test_a_first_attempt_whose_credential_store_fails_still_deactivates_the_principal(world):
    world.store_credentials.side_effect = httpx.ReadTimeout("databricks slow")

    with pytest.raises(httpx.ReadTimeout):
        review._approve(BOT, access_request(status="pending"), "UREV")

    world.deactivate.assert_called_once_with("sp-1")


@pytest.mark.parametrize("published", ["open", "merged", "unknown"])
def test_a_retry_whose_identity_check_fails_keeps_the_principal_when_the_rule_is_or_may_be_published(world, published):
    _principal_with_another_identity(world)
    world.resolved_problem.side_effect = httpx.ConnectError("down")
    if published == "open":
        world.published.return_value = True
    elif published == "merged":
        world.merged_publication.return_value = "https://github.com/o/r/pull/7"
    else:
        world.published.side_effect = httpx.ConnectError("down")

    with pytest.raises(httpx.ConnectError):
        review._approve(BOT, access_request(status="pending"), "UREV")

    world.deactivate.assert_not_called()


def test_a_github_failure_leaves_the_groups_of_a_principal_the_request_does_not_own_taken_back_but_its_state_alone(world):
    world.add_to_groups.return_value = {"gpt-users": "g-1"}
    world.open_pr.side_effect = httpx.ConnectError("github down")

    with pytest.raises(httpx.ConnectError):
        review._approve(BOT, access_request(status="pending", service_principal_provisioned=False), "UREV")

    world.remove_from_groups.assert_called_once_with("sp-1", {"gpt-users": "g-1"})
    world.deactivate.assert_not_called()


def test_a_failure_to_record_the_approval_after_the_pull_request_is_open_does_not_roll_anything_back(world):
    world.add_to_groups.return_value = {"gpt-users": "g-1"}
    world.set_status.side_effect = RuntimeError("database down")

    with pytest.raises(RuntimeError):
        review._approve(BOT, access_request(status="pending"), "UREV")

    world.open_pr.assert_called_once()
    world.remove_from_groups.assert_not_called()
    world.deactivate.assert_not_called()
