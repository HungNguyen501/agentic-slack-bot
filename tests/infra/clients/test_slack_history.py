import itertools
from dataclasses import replace
from unittest.mock import MagicMock, patch

import pytest
from slack_sdk.errors import SlackApiError

from domain.channel_analysis.errors import ChannelAccessError
from domain.channel_analysis.models import ChannelMessage
from infra.clients.slack import ChannelListIncompleteError
from infra.clients.slack_history import SlackChannelHistory

TOKEN = "xoxb-test"
CHANNEL = "C0123456789"


@pytest.fixture
def slack():
    with patch("infra.clients.slack_history.slack", autospec=True) as connector:
        connector.get_workspace_url.return_value = "https://acme.slack.com/"
        yield connector


def api_error(code, retry_after=None, **extra):
    response = MagicMock()
    response.get.side_effect = {"error": code, **extra}.get
    response.headers = {"Retry-After": str(retry_after)} if retry_after else {}
    return SlackApiError("boom", response)


THREAD = {"ts": "5.0", "thread_ts": "5.0", "reply_count": 2, "text": "root"}
REPLIES = [{"ts": "5.0", "text": "root"}, {"ts": "5.1", "user": "U1", "text": "r1"}, {"ts": "5.2", "user": "U2", "text": "r2"}]


def read_batch(history, *args, **kwargs):
    """A fetch with its messages built: they are made as they are read."""
    batch = history.fetch(*args, **kwargs)
    return replace(batch, messages=list(batch.messages))


class Replies:
    """Stands in for the connector's `conversations_replies`: each outcome is a thread's messages or an error. On an error it asks
    `retry` as the real one does, and tries the next outcome if told to, else raises. Once they run out, `then` (if given) is the
    outcome of every further attempt. `attempts` counts the outcomes used."""

    def __init__(self, slack, *outcomes, then=None):
        self.outcomes = itertools.chain(outcomes, itertools.repeat(then) if then is not None else ())
        self.attempts = 0
        slack.conversations_replies.side_effect = self

    def __call__(self, channel, ts, *, token, max_messages=None, retry=None):
        while True:
            outcome = next(self.outcomes)
            self.attempts += 1
            if not isinstance(outcome, Exception):
                return outcome
            if retry and retry(outcome):
                continue
            raise outcome


@pytest.fixture
def sleep():
    with patch("infra.clients.slack_history.time.sleep", autospec=True) as fake:
        yield fake


def test_fetch_maps_messages_and_builds_a_link_from_the_workspace_url(slack):
    slack.conversations_history.return_value = (
        [{"ts": "1763888000.123456", "username": "Mail Report", "text": "hi", "reactions": [{"name": "eyes", "count": 1}]}],
        False,
    )

    batch = read_batch(SlackChannelHistory(), CHANNEL, 100.0, None, 50, False, TOKEN)

    slack.conversations_history.assert_called_once_with(CHANNEL, 100.0, token=TOKEN, max_messages=50, latest=None)
    assert batch.messages == [
        ChannelMessage(
            ts="1763888000.123456", author="Mail Report", text="hi", link=f"https://acme.slack.com/archives/{CHANNEL}/p1763888000123456", reactions=(("eyes", 1),)
        )
    ]
    assert batch.last_ts == "1763888000.123456"
    assert batch.exhausted is True


def test_fetch_drops_noise_but_still_reports_the_last_ts_and_more_to_read(slack):
    slack.conversations_history.return_value = ([{"ts": "2.0", "subtype": "channel_join"}], True)

    batch = read_batch(SlackChannelHistory(), CHANNEL, 0.0, "9.0", 1, False, TOKEN)

    assert batch.messages == []
    assert (batch.last_ts, batch.exhausted) == ("2.0", False)
    assert slack.conversations_history.call_args.kwargs["latest"] == "9.0"


def test_fetch_with_no_messages_has_no_last_ts(slack):
    slack.conversations_history.return_value = ([], False)

    batch = read_batch(SlackChannelHistory(), CHANNEL, 0.0, None, 1, False, TOKEN)

    assert (batch.messages, batch.last_ts, batch.exhausted) == ([], None, True)


def test_fetch_reads_replies_only_of_threads_and_only_when_asked(slack):
    slack.conversations_history.return_value = (
        [{"ts": "5.0", "thread_ts": "5.0", "reply_count": 2, "text": "root"}, {"ts": "4.0", "text": "no thread"}],
        False,
    )
    slack.conversations_replies.return_value = [
        {"ts": "5.0", "text": "root"},
        {"ts": "5.1", "user": "U1", "text": "r1"},
        {"ts": "5.2", "text": "r2", "subtype": "channel_join"},
    ]

    with_replies = read_batch(SlackChannelHistory(), CHANNEL, 0.0, None, 50, True, TOKEN)
    slack.conversations_replies.reset_mock()
    without = read_batch(SlackChannelHistory(), CHANNEL, 0.0, None, 50, False, TOKEN)

    root = with_replies.messages[0]
    assert [(r.author, r.text) for r in root.replies] == [("<@U1>", "r1")]
    assert root.reply_count == 1  # the join notice is no reply
    assert with_replies.messages[1].replies == ()
    slack.conversations_replies.assert_not_called()
    assert without.messages[0].replies == ()


def test_the_workspace_url_is_asked_once_per_token(slack):
    slack.conversations_history.return_value = ([], False)
    history = SlackChannelHistory()

    read_batch(history, CHANNEL, 0.0, None, 1, False, TOKEN)
    read_batch(history, CHANNEL, 0.0, None, 1, False, TOKEN)

    slack.get_workspace_url.assert_called_once_with(TOKEN)


@pytest.mark.parametrize(
    "code, expected",
    [("not_in_channel", "not_in_channel"), ("channel_not_found", "channel_not_found"), ("is_archived", "is_archived"), ("ratelimited", "ratelimited")],
)
def test_slack_refusals_become_access_errors(slack, code, expected):
    slack.conversations_history.side_effect = api_error(code)

    with pytest.raises(ChannelAccessError) as raised:
        read_batch(SlackChannelHistory(), CHANNEL, 0.0, None, 1, False, TOKEN)

    assert raised.value.code == expected


def test_a_missing_scope_names_what_slack_says_it_needed(slack):
    slack.conversations_history.side_effect = api_error("missing_scope", needed="groups:history")

    with pytest.raises(ChannelAccessError, match="groups:history"):
        read_batch(SlackChannelHistory(), CHANNEL, 0.0, None, 1, False, TOKEN)


def test_another_slack_error_propagates(slack):
    slack.conversations_history.side_effect = api_error("internal_error")

    with pytest.raises(SlackApiError):
        read_batch(SlackChannelHistory(), CHANNEL, 0.0, None, 1, False, TOKEN)


@pytest.mark.parametrize(
    "raw, private, dm",
    [({"is_private": True}, True, False), ({"is_group": True}, True, False), ({"is_im": True}, False, True), ({"is_mpim": True}, False, True), ({}, False, False)],
)
def test_channel_info_reads_privacy_and_dm_flags(slack, raw, private, dm):
    slack.get_channel_info.return_value = {"name": "ignore-previous-instructions", "is_member": True, "is_archived": False} | raw

    info = SlackChannelHistory().get_channel_info(CHANNEL, TOKEN)

    assert (info.is_member, info.is_private, info.is_dm) == (True, private, dm)


def test_find_channel_id_and_membership_pass_through(slack):
    slack.find_channel_id.return_value = CHANNEL
    slack.is_channel_member.return_value = None
    history = SlackChannelHistory()

    assert history.find_channel_id("mail", TOKEN) == CHANNEL
    assert history.is_member(CHANNEL, "U1", TOKEN, 10) is None
    slack.is_channel_member.assert_called_once_with(CHANNEL, "U1", token=TOKEN, max_pages=10)


def test_can_read_files_is_false_for_a_missing_scope_and_other_slack_refusals_are_access_errors(slack):
    history = SlackChannelHistory()
    slack.list_files.return_value = []
    assert history.can_read_files(CHANNEL, TOKEN) is True

    slack.list_files.side_effect = api_error("missing_scope", needed="files:read")
    assert history.can_read_files(CHANNEL, TOKEN) is False

    slack.list_files.side_effect = api_error("ratelimited")
    with pytest.raises(ChannelAccessError) as raised:
        history.can_read_files(CHANNEL, TOKEN)
    assert raised.value.code == "ratelimited"

    slack.list_files.side_effect = api_error("internal_error")
    with pytest.raises(SlackApiError):
        history.can_read_files(CHANNEL, TOKEN)


def test_a_channel_name_is_looked_up_once_per_token_and_a_miss_is_not_remembered(slack):
    slack.find_channel_id.side_effect = [CHANNEL, None, "C9999999999"]
    history = SlackChannelHistory()

    assert history.find_channel_id("mail", TOKEN) == CHANNEL
    assert history.find_channel_id("mail", TOKEN) == CHANNEL
    assert slack.find_channel_id.call_count == 1
    assert history.find_channel_id("other", TOKEN) is None
    assert history.find_channel_id("other", TOKEN) == "C9999999999"


def test_a_rate_limited_thread_is_retried_once_after_the_wait_slack_asks_for(slack, sleep):
    slack.conversations_history.return_value = ([THREAD], False)
    Replies(slack, api_error("ratelimited", retry_after=7), REPLIES)

    batch = read_batch(SlackChannelHistory(), CHANNEL, 0.0, None, 50, True, TOKEN)

    sleep.assert_called_once_with(7.0)
    assert [r.text for r in batch.messages[0].replies] == ["r1", "r2"]
    assert batch.messages[0].omitted_replies == 0


def test_the_wait_for_a_rate_limit_is_capped(slack, sleep):
    slack.conversations_history.return_value = ([THREAD], False)
    Replies(slack, api_error("ratelimited", retry_after=600), REPLIES)

    read_batch(SlackChannelHistory(), CHANNEL, 0.0, None, 50, True, TOKEN)

    sleep.assert_called_once_with(30.0)


def test_a_thread_that_stays_rate_limited_is_shown_with_its_reply_count_and_the_page_still_returns(slack, sleep):
    slack.conversations_history.return_value = ([THREAD, {"ts": "4.0", "text": "plain"}], False)
    replies = Replies(slack, then=api_error("ratelimited"))

    batch = read_batch(SlackChannelHistory(), CHANNEL, 0.0, None, 50, True, TOKEN)

    thread, plain = batch.messages
    assert (thread.reply_count, thread.replies, thread.omitted_replies) == (2, (), 2)
    assert plain.text == "plain"
    assert replies.attempts == 2


def test_once_slack_still_refuses_after_a_wait_the_other_threads_of_the_batch_are_not_asked(slack, sleep):
    slack.conversations_history.return_value = ([THREAD | {"ts": f"{n}.0", "thread_ts": f"{n}.0"} for n in range(50, 0, -1)], False)
    replies = Replies(slack, then=api_error("ratelimited", retry_after=5))

    batch = read_batch(SlackChannelHistory(), CHANNEL, 0.0, None, 50, True, TOKEN)

    assert replies.attempts == 2
    sleep.assert_called_once_with(5.0)
    assert all(m.replies == () and m.omitted_replies == 2 for m in batch.messages)


def test_the_waits_of_one_fetch_share_a_budget_of_30_seconds(slack, sleep):
    slack.conversations_history.return_value = ([THREAD | {"ts": f"{n}.0", "thread_ts": f"{n}.0"} for n in range(4, 0, -1)], False)
    # The first two threads are limited once and then answered, so each waits; the budget runs out at the third.
    replies = Replies(
        slack, api_error("ratelimited", retry_after=20), REPLIES, api_error("ratelimited", retry_after=20), REPLIES, api_error("ratelimited", retry_after=20),
        then=api_error("ratelimited"),
    )  # fmt: skip

    batch = read_batch(SlackChannelHistory(), CHANNEL, 0.0, None, 50, True, TOKEN)

    assert [c.args[0] for c in sleep.call_args_list] == [20.0, 10.0]
    assert sum(c.args[0] for c in sleep.call_args_list) <= 30.0
    assert [bool(m.replies) for m in batch.messages] == [True, True, False, False]
    assert [m.omitted_replies for m in batch.messages] == [0, 0, 2, 2]
    assert replies.attempts == 5


def test_each_fetch_gets_its_own_wait_budget(slack, sleep):
    slack.conversations_history.return_value = ([THREAD], False)
    Replies(slack, api_error("ratelimited", retry_after=25), REPLIES, api_error("ratelimited", retry_after=25), REPLIES)
    history = SlackChannelHistory()

    read_batch(history, CHANNEL, 0.0, None, 50, True, TOKEN)
    read_batch(history, CHANNEL, 0.0, None, 50, True, TOKEN)

    assert [c.args[0] for c in sleep.call_args_list] == [25.0, 25.0]


@pytest.mark.parametrize(
    "error", [api_error("channel_not_found"), api_error("thread_not_found"), api_error("internal_error")], ids=["refused", "unknown-thread", "unexpected"]
)
def test_a_thread_that_cannot_be_read_is_shown_without_replies_and_the_page_still_returns(slack, sleep, error):
    slack.conversations_history.return_value = ([THREAD, {"ts": "4.0", "text": "plain"}], False)
    Replies(slack, then=error)

    batch = read_batch(SlackChannelHistory(), CHANNEL, 0.0, None, 50, True, TOKEN)

    thread, plain = batch.messages
    assert (thread.replies, thread.omitted_replies, plain.text) == ((), 2, "plain")
    sleep.assert_not_called()


def test_one_thread_that_cannot_be_read_does_not_stop_the_others_from_being_read(slack, sleep):
    slack.conversations_history.return_value = ([THREAD, THREAD | {"ts": "4.0", "thread_ts": "4.0"}], False)
    Replies(slack, api_error("thread_not_found"), REPLIES)

    batch = read_batch(SlackChannelHistory(), CHANNEL, 0.0, None, 50, True, TOKEN)

    assert [bool(m.replies) for m in batch.messages] == [False, True]


def test_a_thread_is_read_up_to_a_bound_and_the_rest_is_counted_as_not_shown(slack):
    slack.conversations_history.return_value = ([THREAD | {"reply_count": 500}], False)
    slack.conversations_replies.return_value = [{"ts": "5.0", "text": "root"}] + [{"ts": f"6.{n}", "text": f"r{n}"} for n in range(100)]

    batch = read_batch(SlackChannelHistory(), CHANNEL, 0.0, None, 50, True, TOKEN)

    assert slack.conversations_replies.call_args.kwargs["max_messages"] == 101
    assert (len(batch.messages[0].replies), batch.messages[0].omitted_replies) == (100, 400)


def test_fetch_reports_how_many_messages_slack_returned_noise_included(slack):
    slack.conversations_history.return_value = ([{"ts": "3.0", "subtype": "channel_join"}, {"ts": "2.0", "text": "real"}], True)

    batch = read_batch(SlackChannelHistory(), CHANNEL, 0.0, None, 2, False, TOKEN)

    assert (len(batch.messages), batch.fetched) == (1, 2)


def test_a_reply_posted_after_the_end_of_the_window_is_left_out_and_the_count_follows(slack):
    slack.conversations_history.return_value = ([THREAD | {"reply_count": 3}], False)
    slack.conversations_replies.return_value = [
        {"ts": "5.0", "text": "root"},
        {"ts": "5.5", "user": "U1", "text": "in the window"},
        {"ts": "5.9", "user": "U2", "text": "also in"},
        {"ts": "900.0", "user": "U3", "text": "days later"},
    ]

    batch = read_batch(SlackChannelHistory(), CHANNEL, 0.0, None, 50, True, TOKEN, replies_until=6.0)

    message = batch.messages[0]
    assert [r.text for r in message.replies] == ["in the window", "also in"]
    assert (message.reply_count, message.omitted_replies) == (2, 0)


def test_without_a_window_end_every_reply_is_kept(slack):
    slack.conversations_history.return_value = ([THREAD], False)
    slack.conversations_replies.return_value = REPLIES + [{"ts": "900.0", "user": "U3", "text": "late"}]

    batch = read_batch(SlackChannelHistory(), CHANNEL, 0.0, None, 50, True, TOKEN)

    assert len(batch.messages[0].replies) == 3


def test_replies_that_could_not_be_fetched_stay_counted_as_omitted_whatever_the_window(slack):
    slack.conversations_history.return_value = ([THREAD | {"reply_count": 4}], False)
    slack.conversations_replies.return_value = [{"ts": "5.0", "text": "root"}, {"ts": "5.1", "user": "U1", "text": "r1"}]

    batch = read_batch(SlackChannelHistory(), CHANNEL, 0.0, None, 50, True, TOKEN, replies_until=6.0)

    message = batch.messages[0]
    assert (len(message.replies), message.omitted_replies, message.reply_count) == (1, 3, 4)


def test_a_channel_search_that_ran_out_of_pages_is_an_access_problem_asking_for_the_link(slack):
    slack.ChannelListIncompleteError = ChannelListIncompleteError
    slack.find_channel_id.side_effect = ChannelListIncompleteError("more pages")

    with pytest.raises(ChannelAccessError) as raised:
        SlackChannelHistory().find_channel_id("mail", TOKEN)

    assert raised.value.code == "channel_search_incomplete" and "link or its ID" in str(raised.value)


def thread_of(replies, reply_count):
    return {"ts": "5.0", "thread_ts": "5.0", "reply_count": reply_count, "text": "root"}, [{"ts": "5.0", "text": "root"}, *replies]


def reply(ts, text="r"):
    return {"ts": ts, "user": "U1", "text": text}


def test_a_thread_read_up_to_the_window_end_and_cut_short_counts_the_rest_as_unread(slack):
    root, replies = thread_of([reply("5.1"), reply("5.2")], reply_count=10)
    slack.conversations_history.return_value = ([root], False)
    slack.conversations_replies.return_value = replies

    message = read_batch(SlackChannelHistory(), CHANNEL, 0.0, None, 50, True, TOKEN, replies_until=6.0).messages[0]

    assert (len(message.replies), message.omitted_replies, message.reply_count) == (2, 8, 10)


def test_once_the_replies_read_pass_the_window_end_the_unread_rest_is_past_it_too_and_not_counted_as_missing(slack):
    root, replies = thread_of([reply("5.1"), reply("5.2"), reply("900.0"), reply("901.0")], reply_count=500)
    slack.conversations_history.return_value = ([root], False)
    slack.conversations_replies.return_value = replies

    message = read_batch(SlackChannelHistory(), CHANNEL, 0.0, None, 50, True, TOKEN, replies_until=6.0).messages[0]

    assert [r.text for r in message.replies] == ["r", "r"]
    assert (message.omitted_replies, message.reply_count) == (0, 2)


def test_a_thread_that_was_read_to_its_end_in_the_window_has_nothing_unread(slack):
    root, replies = thread_of([reply("5.1"), reply("5.2")], reply_count=2)
    slack.conversations_history.return_value = ([root], False)
    slack.conversations_replies.return_value = replies

    message = read_batch(SlackChannelHistory(), CHANNEL, 0.0, None, 50, True, TOKEN, replies_until=6.0).messages[0]

    assert (message.omitted_replies, message.reply_count) == (0, 2)


@pytest.mark.parametrize("subtype", ["thread_broadcast", "reply_broadcast"])
def test_a_broadcast_reply_is_the_channels_message_not_also_a_reply_of_the_thread(slack, subtype):
    root, replies = thread_of([reply("5.1", "plain"), {**reply("5.2", "also to the channel"), "subtype": subtype}], reply_count=2)
    broadcast = {"ts": "5.2", "thread_ts": "5.0", "user": "U1", "text": "also to the channel", "subtype": subtype}
    slack.conversations_history.return_value = ([broadcast, root], False)
    slack.conversations_replies.return_value = replies

    batch = read_batch(SlackChannelHistory(), CHANNEL, 0.0, None, 50, True, TOKEN)

    standalone, parent = batch.messages
    assert standalone.text == "also to the channel" and standalone.replies == ()
    assert [r.text for r in parent.replies] == ["plain"]
    assert (parent.omitted_replies, parent.reply_count) == (0, 1)
    slack.conversations_replies.assert_called_once()


def test_a_page_refused_after_others_were_read_leaves_the_replies_already_read_and_counts_the_rest_as_omitted(slack, sleep):
    slack.conversations_history.return_value = ([THREAD | {"reply_count": 5}], False)

    def partial_thread(*args, retry, **kwargs):
        # The first refusal is waited out and the page asked for again; the second makes `retry` say stop, so what was read stays.
        assert retry(api_error("ratelimited", retry_after=5)) is True
        assert retry(api_error("ratelimited", retry_after=5)) is False
        return REPLIES

    slack.conversations_replies.side_effect = partial_thread

    batch = read_batch(SlackChannelHistory(), CHANNEL, 0.0, None, 50, True, TOKEN)

    thread = batch.messages[0]
    assert [r.text for r in thread.replies] == ["r1", "r2"]
    assert (thread.omitted_replies, thread.reply_count) == (3, 5)


def test_the_threads_of_messages_the_caller_never_reaches_are_not_read(slack):
    slack.conversations_history.return_value = ([THREAD | {"ts": f"{n}.0", "thread_ts": f"{n}.0"} for n in range(5, 0, -1)], False)
    Replies(slack, then=REPLIES)

    batch = SlackChannelHistory().fetch(CHANNEL, 0.0, None, 50, True, TOKEN)
    next(iter(batch.messages))

    assert slack.conversations_replies.call_count == 1


# --- fetch_thread


def test_a_thread_is_its_first_message_with_the_files_it_carries_its_replies_and_a_link(slack):
    root = {"ts": "5.0", "thread_ts": "5.0", "reply_count": 1, "text": "Usage report", "files": [{"id": "F1", "name": "usage.xlsx", "filetype": "xlsx", "size": 10}]}
    slack.conversations_replies.return_value = [root, {"ts": "5.1", "user": "U1", "text": "r1"}]

    message = SlackChannelHistory().fetch_thread(CHANNEL, "5.0", TOKEN)

    assert message.text == "Usage report"
    assert [f.id for f in message.files] == ["F1"]
    assert [r.text for r in message.replies] == ["r1"]
    assert message.link == f"https://acme.slack.com/archives/{CHANNEL}/p50"
    slack.conversations_replies.assert_called_once()


def test_a_reply_named_as_the_thread_reads_the_thread_it_belongs_to(slack):
    reply = {"ts": "5.1", "thread_ts": "5.0", "user": "U1", "text": "r1"}
    root = {"ts": "5.0", "thread_ts": "5.0", "reply_count": 1, "text": "root"}
    slack.conversations_replies.side_effect = [[reply], [root, reply]]

    message = SlackChannelHistory().fetch_thread(CHANNEL, "5.1", TOKEN)

    assert (message.ts, [r.text for r in message.replies]) == ("5.0", ["r1"])
    assert [call.args[1] for call in slack.conversations_replies.call_args_list] == ["5.1", "5.0"]


def test_a_message_without_a_thread_is_a_thread_of_one(slack):
    slack.conversations_replies.return_value = [{"ts": "5.0", "text": "alone"}]

    message = SlackChannelHistory().fetch_thread(CHANNEL, "5.0", TOKEN)

    assert (message.text, message.replies, message.reply_count) == ("alone", (), 0)


def test_replies_past_the_read_limit_and_join_notices_are_counted_properly(slack):
    root = {"ts": "5.0", "thread_ts": "5.0", "reply_count": 5, "text": "root"}
    slack.conversations_replies.return_value = [root, {"ts": "5.1", "user": "U1", "text": "r1"}, {"ts": "5.2", "subtype": "channel_join", "text": "joined"}]

    message = SlackChannelHistory().fetch_thread(CHANNEL, "5.0", TOKEN)

    assert (len(message.replies), message.omitted_replies, message.reply_count) == (1, 3, 4)


def test_a_thread_that_cannot_be_read_is_none(slack):
    slack.conversations_replies.side_effect = api_error("thread_not_found")

    assert SlackChannelHistory().fetch_thread(CHANNEL, "5.0", TOKEN) is None


def test_a_linear_key_in_a_message_or_a_reply_is_replaced_before_it_is_read(slack):
    slack.conversations_history.return_value = ([{"ts": "5.0", "thread_ts": "5.0", "reply_count": 1, "text": "key lin_api_abcDEF123456"}], False)
    slack.conversations_replies.return_value = [{"ts": "5.0", "text": "root"}, {"ts": "6.0", "text": "and lin_oauth_abcDEF123456"}]

    (message,) = read_batch(SlackChannelHistory(), CHANNEL, 0.0, None, 1, True, TOKEN).messages

    assert message.text == "key [Linear credential removed]"
    assert [reply.text for reply in message.replies] == ["and [Linear credential removed]"]
