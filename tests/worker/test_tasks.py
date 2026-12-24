from unittest.mock import Mock, patch

import pytest
from rq.timeouts import JobTimeoutException
from slack_sdk.errors import SlackApiError, SlackRequestError

from domain.agent.tools import UnattendedRun
from domain.bots.models import BotConfig
from domain.characters.models import Character
from service.agent.agent import AgentReply
from worker import tasks

BOT = BotConfig(bot_id="bot-a", bot_token="xoxb-test", signing_secret=b"secret")


@pytest.fixture(autouse=True)
def mcp_tools():
    with patch("worker.tasks.mcp_tools", autospec=True) as mock:
        mock.changes_note.return_value = ""
        yield mock


def with_placeholder(wiring, ts="placeholder-ts"):
    """Make the patched wiring's thinking service hand out a placeholder with this ts; returns the placeholder."""
    placeholder = wiring.thinking_service.return_value.start.return_value
    placeholder.ts = ts
    return placeholder


def test_process_pr_reminder_runs_the_reminder_for_the_loaded_bot():
    with patch("worker.tasks.wiring", autospec=True) as wiring, patch("worker.tasks.run_reminder", autospec=True) as run_reminder:
        wiring.bot_repository.return_value.get_by_id.return_value = BOT
        tasks.process_pr_reminder("s1", "bot-a")

    wiring.bot_repository.return_value.get_by_id.assert_called_once_with("bot-a")
    run_reminder.assert_called_once_with(BOT, "s1", characters=wiring.character_service.return_value)


@pytest.fixture(autouse=True)
def fresh_bot_user_id_cache():
    tasks._bot_user_id.cache_clear()
    yield
    tasks._bot_user_id.cache_clear()


@pytest.fixture
def bot_user_id():
    with patch("worker.tasks.slack.get_bot_user_id", autospec=True, return_value="UBOT") as lookup:
        yield lookup


@pytest.mark.parametrize(
    "text, expected",
    [
        ("<@UBOT> remind <@U1> and <@U2> about this PR", "remind <@U1> and <@U2> about this PR"),
        ("hey <@UBOT> remind <@U1>", "hey remind <@U1>"),
        ("<@UBOT|bot-name> remind <@U1>", "remind <@U1>"),
        ("<@UBOT>  <@UBOT> what failed?", "what failed?"),
        ("what failed?", "what failed?"),
        ("<@UBOT>", ""),
        ("<@UBOTX> is someone else", "<@UBOTX> is someone else"),
    ],
    ids=["leading", "middle", "with-name", "twice", "no-mention", "only-mention", "similar-id"],
)
def test_strip_bot_mention_keeps_other_peoples_mentions(bot_user_id, text, expected):
    assert tasks._strip_bot_mention(text, "xoxb-1") == expected


def test_strip_bot_mention_looks_the_bot_up_once_per_token(bot_user_id):
    tasks._strip_bot_mention("<@UBOT> a", "xoxb-1")
    tasks._strip_bot_mention("<@UBOT> b", "xoxb-1")

    bot_user_id.assert_called_once_with("xoxb-1")


@pytest.mark.parametrize(
    "error",
    [SlackApiError("nope", {"error": "ratelimited"}), SlackRequestError("bad request"), TimeoutError("timed out"), ConnectionResetError("reset")],
    ids=["api-error", "request-error", "timeout", "connection-reset"],
)
def test_strip_bot_mention_falls_back_to_stripping_every_mention_when_the_lookup_fails(error):
    with patch("worker.tasks.slack.get_bot_user_id", autospec=True, side_effect=error):
        assert tasks._strip_bot_mention("<@UBOT> remind <@U1>", "xoxb-1") == "remind"


def test_reply_to_mention_gives_the_agent_the_other_people_the_request_names():
    with (
        patch("worker.tasks.wiring", autospec=True) as wiring,
        patch("worker.tasks.slack", autospec=True) as slack,
        patch("worker.tasks.run_agent", autospec=True, return_value=AgentReply("done")) as run_agent,
    ):
        wiring.bot_repository.return_value.get_by_id.return_value = BOT
        with_placeholder(wiring)
        slack.get_bot_user_id.return_value = "UBOT"
        slack.split_message.side_effect = lambda text: [text]
        tasks.reply_to_mention("C1", "1.0", "bot-a", user="U9", text="<@UBOT> remind <@U1> <@U2> about this PR")

    assert run_agent.call_args.args[0] == "remind <@U1> <@U2> about this PR"


def test_process_dataset_sync_runs_the_service_for_the_loaded_bot():
    with patch("worker.tasks.wiring", autospec=True) as wiring:
        wiring.bot_repository.return_value.get_by_id.return_value = BOT
        tasks.process_dataset_sync("s1", "bot-a")

    wiring.dataset_sync_service.return_value.run_scheduled_sync.assert_called_once_with(BOT, "s1")


ANNA = Character(name="anna", display_name="Anna", icon_emoji=":star:", bindings=("skill:core",), persona="Speak like Anna.")


@pytest.fixture
def mention():
    """Run reply_to_mention with the agent answering `reply`; yields a function that returns the mocked slack module."""

    def run(reply=None, error=None):
        with (
            patch("worker.tasks.wiring", autospec=True) as wiring,
            patch("worker.tasks.slack", autospec=True) as slack,
                patch("worker.tasks.run_agent", autospec=True, return_value=reply, side_effect=error),
        ):
            wiring.bot_repository.return_value.get_by_id.return_value = BOT
            with_placeholder(wiring)
            slack.get_bot_user_id.return_value = "UBOT"
            slack.split_message.side_effect = lambda text: text.split("|")
            slack.post_message.side_effect = ["reply-ts-1", "reply-ts-2"]
            ts = tasks.reply_to_mention("C1", "1.0", "bot-a", user="U9", text="<@UBOT> which tables?")
        return slack, ts

    return run


def test_a_reply_without_a_character_replaces_the_placeholder_in_place(mention):
    slack, ts = mention(AgentReply("one|two"))

    slack.update_message.assert_called_once_with("C1", "placeholder-ts", "one", token="xoxb-test")
    slack.post_message.assert_called_with("C1", "two", "1.0", token="xoxb-test")
    slack.delete_message.assert_not_called()
    assert ts == "reply-ts-1"


def test_a_reply_with_a_character_is_posted_under_its_name_and_icon_and_the_placeholder_removed(mention):
    slack, ts = mention(AgentReply("one|two", ANNA))

    posted = slack.post_message.call_args_list
    assert [call.args[1] for call in posted] == ["one", "two"]
    assert all(call.args[2] == "1.0" and call.kwargs == {"token": "xoxb-test", "username": "Anna", "icon_emoji": ":star:"} for call in posted)
    slack.update_message.assert_not_called()
    slack.delete_message.assert_called_once_with("C1", "placeholder-ts", token="xoxb-test")
    assert ts == "reply-ts-2"


def test_the_placeholder_is_deleted_after_the_answer_is_posted(mention):
    slack, _ = mention(AgentReply("one", ANNA))

    names = [name for name, *_ in slack.mock_calls if name in {"post_message", "delete_message"}]
    assert names == ["post_message", "delete_message"]


@pytest.mark.parametrize(
    "error",
    [SlackApiError("boom", {"error": "message_not_found"}), SlackRequestError("timeout"), ConnectionResetError("reset")],
    ids=["slack-api-error", "slack-client-error", "os-error"],
)
def test_a_placeholder_that_cannot_be_deleted_does_not_fail_the_reply(error):
    with patch("worker.tasks.slack", autospec=True) as slack:
        slack.delete_message.side_effect = error

        tasks._delete_placeholder("C1", "1.5", "xoxb-test")

    slack.delete_message.assert_called_once_with("C1", "1.5", token="xoxb-test")


def test_a_reply_is_posted_once_even_when_the_placeholder_cannot_be_deleted(mention):
    with patch("worker.tasks.slack.delete_message", autospec=True, side_effect=SlackRequestError("timeout")):
        slack, ts = mention(AgentReply("one", ANNA))

    assert ts == "reply-ts-1"
    assert [call.args[1] for call in slack.post_message.call_args_list] == ["one"]


def test_an_agent_that_raises_gets_the_plain_apology_in_place(mention):
    slack, _ = mention(error=RuntimeError("boom"))

    assert "Sorry, I ran into an error" in slack.update_message.call_args.args[2]
    slack.delete_message.assert_not_called()


def test_an_empty_reply_removes_the_placeholder_whatever_the_character(mention):
    slack, ts = mention(AgentReply("", ANNA))

    slack.delete_message.assert_called_once_with("C1", "placeholder-ts", token="xoxb-test")
    slack.update_message.assert_not_called()
    assert ts == "1.0"


@pytest.fixture
def scheduled():
    def run(reply=None, error=None):
        with (
            patch("worker.tasks.wiring", autospec=True) as wiring,
            patch("worker.tasks.slack", autospec=True) as slack,
            patch("worker.tasks.run_agent", autospec=True, return_value=reply, side_effect=error),
            patch("worker.tasks.summarize_answer", autospec=True, return_value="the summary") as summarize,
        ):
            wiring.bot_repository.return_value.get_by_id.return_value = BOT
            slack.split_message.side_effect = lambda text: [text]
            slack.post_message.side_effect = ["header-ts", "answer-ts"]
            ts = tasks.process_scheduled_question("C1", "how many jobs failed?", "bot-a")
        return slack, summarize, ts

    return run


def test_a_scheduled_answer_is_posted_under_the_character_and_summarized_in_its_voice(scheduled):
    slack, summarize, ts = scheduled(AgentReply("full answer", ANNA))

    summarize.assert_called_once_with("how many jobs failed?", "full answer", ANNA)
    assert slack.post_message.call_args_list[1].args[:3] == ("C1", "full answer", "header-ts")
    assert slack.post_message.call_args_list[1].kwargs == {"token": "xoxb-test", "username": "Anna", "icon_emoji": ":star:"}
    assert ts == "answer-ts"


def test_a_scheduled_answer_without_a_character_is_posted_as_the_bot(scheduled):
    slack, summarize, _ = scheduled(AgentReply("full answer"))

    summarize.assert_called_once_with("how many jobs failed?", "full answer", None)
    assert slack.post_message.call_args_list[1].kwargs == {"token": "xoxb-test"}


def test_a_scheduled_question_that_fails_apologizes_as_the_bot(scheduled):
    slack, _, _ = scheduled(error=RuntimeError("boom"))

    assert "Sorry, I ran into an error" in slack.post_message.call_args_list[1].args[1]
    assert slack.post_message.call_args_list[1].kwargs == {"token": "xoxb-test"}


def test_a_scheduled_question_may_use_the_channel_analysis_tools_as_the_admin_it_runs_for():
    with (
        patch("worker.tasks.wiring", autospec=True) as wiring,
        patch("worker.tasks.slack", autospec=True) as slack,
        patch("worker.tasks.run_agent", autospec=True, return_value=AgentReply("answer")) as run_agent,
        patch("worker.tasks.summarize_answer", autospec=True, return_value="summary"),
    ):
        wiring.bot_repository.return_value.get_by_id.return_value = BOT
        slack.split_message.side_effect = lambda text: [text]
        slack.post_message.return_value = "ts"
        tasks.process_scheduled_question("C1", "analyze the reports channel", "bot-a", run_as="UADMIN")

    assert run_agent.call_args.kwargs["unattended"] == UnattendedRun(frozenset({"channel_analysis"}), "UADMIN")
    assert "user_id" not in run_agent.call_args.kwargs


def test_a_scheduled_question_of_a_schedule_with_no_owner_runs_with_no_one_to_read_channels_as():
    with (
        patch("worker.tasks.wiring", autospec=True) as wiring,
        patch("worker.tasks.slack", autospec=True) as slack,
        patch("worker.tasks.run_agent", autospec=True, return_value=AgentReply("answer")) as run_agent,
        patch("worker.tasks.summarize_answer", autospec=True, return_value="summary"),
    ):
        wiring.bot_repository.return_value.get_by_id.return_value = BOT
        slack.split_message.side_effect = lambda text: [text]
        slack.post_message.return_value = "ts"
        tasks.process_scheduled_question("C1", "what failed?", "bot-a")

    assert run_agent.call_args.kwargs["unattended"].run_as is None


def test_a_mention_never_gets_unattended_categories():
    with (
        patch("worker.tasks.wiring", autospec=True) as wiring,
        patch("worker.tasks.slack", autospec=True) as slack,
        patch("worker.tasks.run_agent", autospec=True, return_value=AgentReply("done")) as run_agent,
    ):
        wiring.bot_repository.return_value.get_by_id.return_value = BOT
        with_placeholder(wiring)
        slack.get_bot_user_id.return_value = "UBOT"
        slack.split_message.side_effect = lambda text: [text]
        tasks.reply_to_mention("C1", "1.0", "bot-a", user="U9", text="<@UBOT> hi")

    assert "unattended" not in run_agent.call_args.kwargs


def test_a_job_timeout_in_the_agent_is_one_apology_and_not_a_failed_job_that_rq_would_retry():
    with (
        patch("worker.tasks.wiring", autospec=True) as wiring,
        patch("worker.tasks.slack", autospec=True) as slack,
        patch("worker.tasks.run_agent", autospec=True, side_effect=JobTimeoutException("Task exceeded maximum timeout value (600 seconds)")),
    ):
        wiring.bot_repository.return_value.get_by_id.return_value = BOT
        with_placeholder(wiring)
        slack.get_bot_user_id.return_value = "UBOT"
        slack.split_message.side_effect = lambda text: [text]
        slack.post_message.return_value = "thinking-ts"
        tasks.reply_to_mention("C1", "1.0", "bot-a", user="U9", text="<@UBOT> analyze the reports channel")

    assert "Sorry, I ran into an error" in slack.update_message.call_args.args[2]


# --- the thinking placeholder in a mention ---------------------------------------------------------

def test_a_new_mention_starts_the_placeholder_for_the_loaded_bot_and_stops_it_before_the_answer():
    with (
        patch("worker.tasks.wiring", autospec=True) as wiring,
        patch("worker.tasks.slack", autospec=True) as slack,
        patch("worker.tasks.run_agent", autospec=True, return_value=AgentReply("done")),
    ):
        wiring.bot_repository.return_value.get_by_id.return_value = BOT
        thinking = with_placeholder(wiring)
        slack.get_bot_user_id.return_value = "UBOT"
        slack.split_message.side_effect = lambda text: [text]
        calls = Mock()
        calls.attach_mock(thinking.stop, "stop")
        calls.attach_mock(slack.update_message, "update_message")
        tasks.reply_to_mention("C1", "1.0", "bot-a", user="U9", text="<@UBOT> which tables?")

    wiring.thinking_service.return_value.start.assert_called_once_with("C1", "1.0", BOT)
    assert [name for name, *_ in calls.mock_calls] == ["stop", "update_message"]
    slack.update_message.assert_called_once_with("C1", "placeholder-ts", "done", token="xoxb-test")


def test_the_placeholder_is_stopped_even_when_the_agent_raises():
    with (
        patch("worker.tasks.wiring", autospec=True) as wiring,
        patch("worker.tasks.slack", autospec=True) as slack,
        patch("worker.tasks.run_agent", autospec=True, side_effect=RuntimeError("boom")),
    ):
        wiring.bot_repository.return_value.get_by_id.return_value = BOT
        thinking = with_placeholder(wiring)
        slack.get_bot_user_id.return_value = "UBOT"
        slack.split_message.side_effect = lambda text: [text]
        tasks.reply_to_mention("C1", "1.0", "bot-a", user="U9", text="<@UBOT> which tables?")

    thinking.stop.assert_called_once_with()


def test_a_review_decision_uses_the_same_placeholder():
    with (
        patch("worker.tasks.wiring", autospec=True) as wiring,
        patch("worker.tasks.slack", autospec=True) as slack,
        patch("worker.tasks.review.handle_review_decision", autospec=True, return_value="approved"),
        patch("worker.tasks.record_thread_messages", autospec=True),
    ):
        wiring.bot_repository.return_value.get_by_id.return_value = BOT
        thinking = with_placeholder(wiring)
        slack.get_bot_user_id.return_value = "UBOT"
        tasks.reply_to_mention("C1", "1.0", "bot-a", user="U9", text="<@UBOT> approve 6f1c2a9e-1b7d-4c1e-9a55-3f0c2d7e8a11")

    wiring.thinking_service.return_value.start.assert_called_once_with("C1", "1.0", BOT)
    thinking.stop.assert_called_once_with()
    slack.update_message.assert_called_once_with("C1", "placeholder-ts", "approved", token="xoxb-test")


def test_a_cancel_that_names_no_request_of_the_thread_goes_to_the_agent_not_the_review_path():
    with (
        patch("worker.tasks.wiring", autospec=True) as wiring,
        patch("worker.tasks.slack", autospec=True) as slack,
        patch("worker.tasks.run_agent", autospec=True, return_value=AgentReply("removed the schedule")) as run_agent,
        patch("worker.tasks.review.claims", autospec=True, return_value=False),
        patch("worker.tasks.review.handle_review_decision", autospec=True) as handle,
    ):
        wiring.bot_repository.return_value.get_by_id.return_value = BOT
        with_placeholder(wiring)
        slack.get_bot_user_id.return_value = "UBOT"
        slack.split_message.side_effect = lambda text: [text]
        tasks.reply_to_mention("C1", "1.0", "bot-a", user="U9", text="<@UBOT> cancel 6f1c2a9e-1b7d-4c1e-9a55-3f0c2d7e8a11")

    handle.assert_not_called()
    run_agent.assert_called_once()


def test_a_confirmed_cancel_is_handled_by_the_review_path_with_the_same_placeholder():
    with (
        patch("worker.tasks.wiring", autospec=True) as wiring,
        patch("worker.tasks.slack", autospec=True) as slack,
        patch("worker.tasks.review.handle_review_decision", autospec=True, return_value="cancelled") as handle,
        patch("worker.tasks.record_thread_messages", autospec=True),
        patch("worker.tasks.run_agent", autospec=True) as run_agent,
    ):
        wiring.bot_repository.return_value.get_by_id.return_value = BOT
        with_placeholder(wiring)
        slack.get_bot_user_id.return_value = "UBOT"
        tasks.reply_to_mention("C1", "1.0", "bot-a", user="UREV", text="<@UBOT> confirm cancel 6f1c2a9e-1b7d-4c1e-9a55-3f0c2d7e8a11")

    handle.assert_called_once_with(BOT, "C1", "1.0", "UREV", "confirm cancel", "6f1c2a9e-1b7d-4c1e-9a55-3f0c2d7e8a11")
    run_agent.assert_not_called()
    slack.update_message.assert_called_once_with("C1", "placeholder-ts", "cancelled", token="xoxb-test")


def test_several_request_ids_in_one_review_message_are_answered_with_a_prompt():
    ids = "6f1c2a9e-1b7d-4c1e-9a55-3f0c2d7e8a11 7a2d3bf0-2c8e-4d2f-8b66-4a1d3e8f9b22"
    with (
        patch("worker.tasks.wiring", autospec=True) as wiring,
        patch("worker.tasks.slack", autospec=True) as slack,
        patch("worker.tasks.review.handle_review_decision", autospec=True) as handle,
    ):
        wiring.bot_repository.return_value.get_by_id.return_value = BOT
        slack.get_bot_user_id.return_value = "UBOT"
        tasks.reply_to_mention("C1", "1.0", "bot-a", user="UREV", text=f"<@UBOT> approve {ids}")

    handle.assert_not_called()
    assert "one request id at a time" in slack.post_message.call_args.args[1]


@pytest.mark.parametrize("text", ["<@UBOT> use lin_api_abcDEF123456", "<@UBOT> use [Linear credential removed]"])
def test_a_mention_holding_a_linear_credential_is_refused_without_a_model_call(text):
    with (
        patch("worker.tasks.wiring", autospec=True) as wiring,
        patch("worker.tasks.slack", autospec=True) as slack,
        patch("worker.tasks.run_agent", autospec=True) as run_agent,
        patch("worker.tasks.review", autospec=True) as review,
    ):
        wiring.bot_repository.return_value.get_by_id.return_value = BOT
        tasks.reply_to_mention("C1", "1.0", "bot-a", user="U9", text=text)

    run_agent.assert_not_called()
    review.parse_review_command.assert_not_called()
    wiring.thinking_service.assert_not_called()
    assert "lin_api_" not in slack.post_message.call_args.args[1]
    assert "didn't read it" in slack.post_message.call_args.args[1]
