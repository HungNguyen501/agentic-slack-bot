from unittest.mock import patch

from api import service_principal_secrets as tools
from domain.access_control.errors import AccessControlRequestError
from domain.bots.models import BotConfig

BOT = BotConfig(bot_id="bot-a", bot_token="xoxb-test", signing_secret=b"secret")


def test_a_malformed_email_is_refused_without_calling_the_service():
    with patch("api.service_principal_secrets.issue_secret_link", autospec=True) as issue:
        reply = tools.dispatch_secret_generation_tool({"service_account": "not-an-email"}, "U1", "C1", BOT)

    assert "doesn't look like a valid email" in reply
    issue.assert_not_called()


def test_the_service_gets_the_trimmed_email_the_caller_and_the_bot():
    with patch("api.service_principal_secrets.issue_secret_link", autospec=True, return_value="link") as issue:
        reply = tools.dispatch_secret_generation_tool({"service_account": " svc@example.com "}, "U1", "C1", BOT)

    assert reply == "link"
    issue.assert_called_once_with("svc@example.com", "U1", "C1", "bot-a")


def test_a_refusal_is_returned_as_the_reply():
    with patch("api.service_principal_secrets.issue_secret_link", autospec=True, side_effect=AccessControlRequestError("Sorry.")):
        assert tools.dispatch_secret_generation_tool({"service_account": "svc@example.com"}, "U1", "C1", BOT) == "Sorry."
