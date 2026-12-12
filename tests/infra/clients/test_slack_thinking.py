from types import SimpleNamespace
from unittest.mock import patch

import pytest
from slack_sdk.errors import SlackApiError

from domain.bots.configs import BotsConfigs
from domain.bots.errors import MessageRateLimitedError
from infra.clients.slack_thinking import SlackThinkingMessages


def api_error(status_code, headers=None):
    return SlackApiError("failed", SimpleNamespace(status_code=status_code, headers=headers or {}))


def test_post_replies_in_the_thread_and_returns_the_ts():
    with patch("infra.clients.slack_thinking.slack", autospec=True) as slack:
        slack.post_message.return_value = "1.5"

        ts = SlackThinkingMessages().post("C1", "1.0", ":eyes:", "xoxb-test")

    assert ts == "1.5"
    slack.post_message.assert_called_once_with("C1", ":eyes:", "1.0", token="xoxb-test")


def test_update_edits_the_message():
    with patch("infra.clients.slack_thinking.slack", autospec=True) as slack:
        SlackThinkingMessages().update("C1", "1.5", ":eyes: :eyes:", "xoxb-test")

    slack.update_message.assert_called_once_with("C1", "1.5", ":eyes: :eyes:", token="xoxb-test")


def test_a_429_becomes_a_rate_limit_error_with_the_wait_slack_asked_for():
    with patch("infra.clients.slack_thinking.slack", autospec=True) as slack:
        slack.update_message.side_effect = api_error(429, {"Retry-After": "7"})

        with pytest.raises(MessageRateLimitedError) as raised:
            SlackThinkingMessages().update("C1", "1.5", "x", "xoxb-test")

    assert raised.value.retry_after == 7.0


def test_a_429_without_a_wait_uses_the_default():
    with patch("infra.clients.slack_thinking.slack", autospec=True) as slack:
        slack.update_message.side_effect = api_error(429)

        with pytest.raises(MessageRateLimitedError) as raised:
            SlackThinkingMessages().update("C1", "1.5", "x", "xoxb-test")

    assert raised.value.retry_after == BotsConfigs.DEFAULT_RETRY_AFTER_SECONDS


def test_any_other_slack_error_propagates_unchanged():
    error = api_error(500)
    with patch("infra.clients.slack_thinking.slack", autospec=True) as slack:
        slack.update_message.side_effect = error

        with pytest.raises(SlackApiError) as raised:
            SlackThinkingMessages().update("C1", "1.5", "x", "xoxb-test")

    assert raised.value is error
