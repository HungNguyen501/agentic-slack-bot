from unittest.mock import create_autospec

import pytest

from domain.bots.errors import BotNotFoundError, ThinkingAnimationError
from domain.bots.models import BotConfig, ThinkingAnimation
from service.bots.settings import BotSettingsService
from api import bots as tools

BOT = BotConfig(bot_id="bot-a", bot_token="xoxb-test", signing_secret=b"secret")


@pytest.fixture
def service():
    return create_autospec(BotSettingsService, instance=True)


def test_get_describes_an_animated_emoji(service):
    service.get_thinking_animation.return_value = ThinkingAnimation(":eyes:", True)

    reply = tools.dispatch_bot_settings_tool("get_thinking_animation", {}, "U1", BOT, service)

    service.get_thinking_animation.assert_called_once_with("bot-a")
    assert "is on and uses :eyes:" in reply


def test_get_describes_a_static_placeholder(service):
    service.get_thinking_animation.return_value = ThinkingAnimation(":eyes:", False)

    assert "is off" in tools.dispatch_bot_settings_tool("get_thinking_animation", {}, "U1", BOT, service)


def test_update_passes_only_what_was_given_and_says_when_it_applies(service):
    service.update_thinking_animation.return_value = ThinkingAnimation(":hourglass:", True)

    reply = tools.dispatch_bot_settings_tool("update_thinking_animation", {"emoji": ":hourglass:"}, "U1", BOT, service)

    service.update_thinking_animation.assert_called_once_with("bot-a", ":hourglass:", None, False)
    assert reply.startswith("Saved.") and ":hourglass:" in reply and "next request" in reply


def test_update_passes_enabled_and_reset(service):
    service.update_thinking_animation.return_value = ThinkingAnimation(":eyes:", False)

    tools.dispatch_bot_settings_tool("update_thinking_animation", {"enabled": False}, "U1", BOT, service)
    tools.dispatch_bot_settings_tool("update_thinking_animation", {"reset": True}, "U1", BOT, service)

    assert [call.args[1:] for call in service.update_thinking_animation.call_args_list] == [(None, False, False), (None, None, True)]


@pytest.mark.parametrize("args", [{"emoji": 5}, {"enabled": "false"}, {"reset": "yes"}], ids=["emoji", "enabled", "reset"])
def test_update_refuses_a_wrong_shaped_argument_without_calling_the_service(service, args):
    reply = tools.dispatch_bot_settings_tool("update_thinking_animation", args, "U1", BOT, service)

    assert "must be" in reply
    service.update_thinking_animation.assert_not_called()


def test_a_refusal_of_the_service_is_handed_back_as_it_is(service):
    service.update_thinking_animation.side_effect = ThinkingAnimationError("Nothing to change")

    assert tools.dispatch_bot_settings_tool("update_thinking_animation", {}, "U1", BOT, service) == "Nothing to change"


def test_an_inactive_bot_is_reported(service):
    service.update_thinking_animation.side_effect = BotNotFoundError("bot-a")

    assert "no longer active" in tools.dispatch_bot_settings_tool("update_thinking_animation", {"enabled": True}, "U1", BOT, service)


def test_an_unexpected_failure_is_reported_not_raised(service):
    service.get_thinking_animation.side_effect = RuntimeError("db down")

    assert tools.dispatch_bot_settings_tool("get_thinking_animation", {}, "U1", BOT, service) == "Error executing get_thinking_animation: db down"


def test_an_unknown_tool_is_reported(service):
    assert tools.dispatch_bot_settings_tool("nope", {}, "U1", BOT, service) == "Unknown bot settings tool: nope"
