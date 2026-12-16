import threading
from unittest.mock import patch

import pytest
from openai import APITimeoutError

from domain.access_control.errors import CheckUnavailableError
from infra.clients import openai_access_review
from infra.clients.openai_client import ChatResult


def test_review_answer_asks_for_json_without_retries_and_with_the_given_timeout():
    with patch("infra.clients.openai_access_review.openai_client.chat_completion_with_usage", autospec=True, return_value=ChatResult('{"reviews": []}', 10, 5)) as call:
        answer = openai_access_review.review_answer("be careful", "{}", 7.0)

    assert answer == {"reviews": []}
    messages = call.call_args.args[0]
    assert messages == [{"role": "system", "content": "be careful"}, {"role": "user", "content": "{}"}]
    assert call.call_args.kwargs["json_object"] is True
    assert call.call_args.kwargs["max_retries"] == 0
    assert call.call_args.kwargs["timeout"] == 7.0


def test_review_answer_reports_a_failed_call_as_unavailable():
    with (
        patch("infra.clients.openai_access_review.openai_client.chat_completion_with_usage", autospec=True, side_effect=APITimeoutError(request=None)),
        pytest.raises(CheckUnavailableError, match="APITimeoutError"),
    ):
        openai_access_review.review_answer("x", "{}", 7.0)


@pytest.mark.parametrize("text", ["not json", "[1, 2]", ""])
def test_review_answer_reports_an_answer_that_is_not_a_json_object_as_unavailable(text):
    with (
        patch("infra.clients.openai_access_review.openai_client.chat_completion_with_usage", autospec=True, return_value=ChatResult(text, 1, 1)),
        pytest.raises(CheckUnavailableError),
    ):
        openai_access_review.review_answer("x", "{}", 7.0)


def test_review_answer_stops_waiting_when_the_whole_call_passes_the_deadline():
    release = threading.Event()

    def trickle(*args, **kwargs):
        release.wait(5)
        return ChatResult('{"reviews": []}', 1, 1)

    try:
        with (
            patch("infra.clients.openai_access_review.openai_client.chat_completion_with_usage", autospec=True, side_effect=trickle),
            pytest.raises(CheckUnavailableError, match="no answer within"),
        ):
            openai_access_review.review_answer("x", "{}", 0.1)
    finally:
        release.set()
