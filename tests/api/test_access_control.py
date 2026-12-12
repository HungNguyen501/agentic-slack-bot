from unittest.mock import create_autospec

from api import access_control as tools
from domain.access_control.configs import AccessControlConfigs
from domain.access_control.errors import AccessControlRequestError
from domain.bots.models import BotConfig
from service.access_control.request_form import DataAccessFormService

BOT = BotConfig(bot_id="bot-a", bot_token="xoxb-test", signing_secret=b"secret")


def test_a_posted_button_is_answered_with_the_posted_message():
    form = create_autospec(DataAccessFormService, instance=True)

    reply = tools.dispatch_data_access_tool({"request_type": "r"}, "U1", "C1", "1.0", BOT, form)

    assert reply == AccessControlConfigs.ACCESS_REQUEST_POSTED_MESSAGE
    form.open_form.assert_called_once_with(BOT, "r", "C1", "1.0", "U1")


def test_a_refusal_is_returned_as_the_reply():
    form = create_autospec(DataAccessFormService, instance=True)
    form.open_form.side_effect = AccessControlRequestError("Sorry, not here.")

    assert tools.dispatch_data_access_tool({"request_type": "r"}, "U1", "C1", "1.0", BOT, form) == "Sorry, not here."
