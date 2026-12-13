from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from tests.support.access_requests import REPO, access_request

from domain.access_control.errors import RepoSettingsError
from domain.bots.models import BotConfig
from service.access_control import review

BOT = MagicMock(spec=BotConfig, bot_id="data-nerd")


@pytest.fixture(name="world")
def world_fixture():
    """Every outside call of an approval, stubbed; the request is a pending service principal one."""
    names = {
        "category": "get_access_request_category",
        "authorized": "channel_authorized",
        "settings": "data_platform_repo.repo_settings",
        "find_or_create": "service_principals.find_or_create_service_principal",
        "add_to_groups": "service_principals.add_to_groups",
        "list_principals": "service_principals.list_service_principals",
        "base_emails": "data_platform_repo.base_rule_emails",
        "open_pr": "data_platform_repo.open_data_access_pr",
        "approved_on_ticket": "list_approved_access_requests",
        "mark_provisioned": "mark_provisioned",
        "set_status": "update_access_request_status",
    }
    with ExitStack() as stack:
        mocks = {key: stack.enter_context(patch(f"service.access_control.review.{target}", autospec=True)) for key, target in names.items()}
        w = SimpleNamespace(**mocks)
        w.authorized.return_value = True
        w.settings.return_value = REPO
        w.find_or_create.return_value = review.service_principals.ResolvedPrincipal(
            {"displayName": "svc-jane@example.com", "applicationId": "app-1", "id": "sp-1"}, provisioned=True
        )
        w.list_principals.return_value = []
        w.base_emails.return_value = set()
        w.approved_on_ticket.return_value = []
        w.open_pr.return_value = "https://github.com/100xteam-ai/data-platform/pull/9"
        yield w


def test_unusable_repository_settings_refuse_the_approval_before_a_service_principal_is_created(world):
    world.settings.side_effect = RepoSettingsError("the `data-platform-repo` skill has no ```config block")

    reply = review._approve(BOT, access_request(status="pending"), "C1", "UREV")

    assert "can't read the data platform repository settings" in reply
    world.find_or_create.assert_not_called()
    world.mark_provisioned.assert_not_called()
    world.add_to_groups.assert_not_called()
    world.open_pr.assert_not_called()
    world.set_status.assert_not_called()


def test_an_approval_opens_the_pull_request_with_the_settings_and_names_the_repository_in_its_reply(world):
    reply = review._approve(BOT, access_request(status="pending"), "C1", "UREV")

    world.base_emails.assert_called_once_with(REPO)
    assert world.open_pr.call_args.args[0] == REPO
    assert "data-platform's CI/CD" in reply
    world.set_status.assert_called_once()
