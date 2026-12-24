import asyncio
import json
import threading
import time
from unittest.mock import MagicMock, patch

import pytest
from redis.exceptions import ConnectionError as RedisConnectionError

from domain.access_control.access_request_options import FormOptions
from domain.bots.models import BotConfig, BotSettings
from domain.bots.ports import BotRepository
from receiver import app
from receiver.app import ReceiverConfigs
from receiver.bot_cache import CachedBotLookup

OPTIONS = FormOptions(locations_by_company={"Eaze": ["Eaze"]}, market_codes=["CA"], company_keys=["eaze_com"], tags=["transaction"])


@pytest.fixture
def form_redis():
    with patch("receiver.app.form_redis", autospec=True) as form_redis:
        yield form_redis


def test_a_button_with_a_snapshot_loads_its_options(form_redis):
    form_redis.get.return_value = OPTIONS.to_json().encode()

    assert app._load_form_options({"options_token": "tok"}) == OPTIONS
    form_redis.get.assert_called_once_with("access_form_options:tok")


def test_a_button_without_a_token_has_no_options_and_never_touches_redis(form_redis):
    assert app._load_form_options({}) is None
    form_redis.get.assert_not_called()


def test_an_expired_snapshot_counts_as_no_options(form_redis):
    form_redis.get.return_value = None

    assert app._load_form_options({"options_token": "tok"}) is None


def test_an_unreadable_snapshot_counts_as_no_options_instead_of_failing_the_click(form_redis):
    form_redis.get.return_value = b'{"tags": []}'

    assert app._load_form_options({"options_token": "tok"}) is None


def test_the_form_lookup_uses_its_own_client_with_short_timeouts_and_no_retries():
    pool = app.form_redis.connection_pool.connection_kwargs

    assert pool["socket_timeout"] == ReceiverConfigs.FORM_OPTIONS_DEADLINE_SECONDS
    assert pool["socket_connect_timeout"] == ReceiverConfigs.FORM_OPTIONS_DEADLINE_SECONDS
    assert app.form_redis is not app.redis_conn
    assert app.form_redis.get_retry().get_retries() == 0


def test_a_lookup_within_the_deadline_returns_the_options():
    with patch("receiver.app._load_form_options", autospec=True, return_value=OPTIONS):
        assert asyncio.run(app._form_options_within_deadline({"options_token": "tok"})) == OPTIONS


def test_a_lookup_that_runs_past_the_deadline_fails_promptly_instead_of_waiting_for_redis():
    async def timed_lookup():
        started = time.monotonic()
        with pytest.raises(app.FormOptionsUnavailableError):
            await app._form_options_within_deadline({"options_token": "tok"})
        return time.monotonic() - started  # measured inside the loop: asyncio.run itself later waits for the sleeping thread

    slow_lookup = patch("receiver.app._load_form_options", autospec=True, side_effect=lambda value: time.sleep(0.5))
    with patch.object(ReceiverConfigs, "FORM_OPTIONS_DEADLINE_SECONDS", 0.05), slow_lookup:
        assert asyncio.run(timed_lookup()) < 0.4


def test_a_redis_error_becomes_a_lookup_failure_rather_than_a_server_error():
    with (
        patch("receiver.app._load_form_options", autospec=True, side_effect=RedisConnectionError("down")),
        pytest.raises(app.FormOptionsUnavailableError, match="down"),
    ):
        asyncio.run(app._form_options_within_deadline({"options_token": "tok"}))


class FakeLookup:
    """Stands in for the receiver's bot lookup: what it remembers, and what the database now holds."""

    def __init__(self, remembered: BotConfig, stored: BotConfig) -> None:
        self.remembered, self.stored = remembered, stored
        self.reads = 0

    def get_by_app_id(self, app_id: str) -> BotConfig:
        return self.remembered

    def reload(self, app_id: str) -> BotConfig:
        self.reads += 1
        self.remembered = self.stored
        return self.stored


def signed_with(secret: bytes):
    return lambda candidate, *rest: candidate == secret


def test_a_request_signed_with_a_rotated_secret_is_accepted_after_one_fresh_read():
    old = BotConfig(bot_id="bot-a", bot_token="xoxb-test", signing_secret=b"old", settings=BotSettings(app_id="A_BOT"))
    rotated = BotConfig(bot_id="bot-a", bot_token="xoxb-test", signing_secret=b"rotated", settings=BotSettings(app_id="A_BOT"))
    lookup = FakeLookup(remembered=old, stored=rotated)
    with (
        patch("receiver.app.wiring.bot_lookup", autospec=True, return_value=lookup),
        patch("receiver.app.verify_slack_signature", side_effect=signed_with(b"rotated")),
    ):
        bot = asyncio.run(app._verified_bot({"api_app_id": "A_BOT"}, b"{}", "1", "v0=x"))

    assert bot is rotated
    assert lookup.reads == 1


def test_a_request_with_a_wrong_signature_is_refused_after_the_fresh_read_too():
    same = BotConfig(bot_id="bot-a", bot_token="xoxb-test", signing_secret=b"secret", settings=BotSettings(app_id="A_BOT"))
    lookup = FakeLookup(remembered=same, stored=same)
    with (
        patch("receiver.app.wiring.bot_lookup", autospec=True, return_value=lookup),
        patch("receiver.app.verify_slack_signature", side_effect=signed_with(b"another")),
        pytest.raises(app.HTTPException) as refused,
    ):
        asyncio.run(app._verified_bot({"api_app_id": "A_BOT"}, b"{}", "1", "v0=x"))

    assert refused.value.status_code == 401
    assert lookup.reads == 1


def test_a_request_that_checks_out_against_the_remembered_bot_reads_nothing_more():
    same = BotConfig(bot_id="bot-a", bot_token="xoxb-test", signing_secret=b"secret", settings=BotSettings(app_id="A_BOT"))
    lookup = FakeLookup(remembered=same, stored=same)
    with (
        patch("receiver.app.wiring.bot_lookup", autospec=True, return_value=lookup),
        patch("receiver.app.verify_slack_signature", side_effect=signed_with(b"secret")),
    ):
        assert asyncio.run(app._verified_bot({"api_app_id": "A_BOT"}, b"{}", "1", "v0=x")) is same

    assert lookup.reads == 0


def test_a_forged_request_against_a_cold_cache_costs_one_database_read_not_two():
    stored = BotConfig(bot_id="bot-a", bot_token="xoxb-test", signing_secret=b"secret", settings=BotSettings(app_id="A_BOT"))
    repository = MagicMock(spec_set=BotRepository)
    repository.get_by_app_id.return_value = stored
    with (
        patch("receiver.app.wiring.bot_lookup", autospec=True, return_value=CachedBotLookup(repository)),
        patch("receiver.app.verify_slack_signature", autospec=True, return_value=False),
        pytest.raises(app.HTTPException),
    ):
        asyncio.run(app._verified_bot({"api_app_id": "A_BOT"}, b"{}", "1", "v0=forged"))

    repository.get_by_app_id.assert_called_once_with("A_BOT")


def test_a_request_for_an_app_with_no_active_bot_is_refused_with_a_server_error():
    lookup = MagicMock(spec_set=["get_by_app_id", "reload"])
    lookup.get_by_app_id.return_value = None
    with (
        patch("receiver.app.wiring.bot_lookup", autospec=True, return_value=lookup),
        pytest.raises(app.HTTPException) as refused,
    ):
        asyncio.run(app._verified_bot({"api_app_id": "A_NONE"}, b"{}", "1", "v0=x"))

    assert refused.value.status_code == 500


def test_the_bot_lookup_runs_off_the_event_loop():
    async def run():
        loop_thread = threading.get_ident()
        seen = []
        with (
            patch("receiver.app._resolve_bot", autospec=True, side_effect=lambda *a: seen.append(threading.get_ident()) or MagicMock(signing_secret=b"s")),
            patch("receiver.app.verify_slack_signature", autospec=True, return_value=True),
        ):
            await app._verified_bot({"api_app_id": "A_BOT"}, b"{}", "1", "v0=x")
        return loop_thread, seen

    loop_thread, seen = asyncio.run(run())

    assert seen and loop_thread not in seen


class FakeRequest:
    def __init__(self, payload: dict) -> None:
        self._body = json.dumps(payload).encode()
        self.headers: dict = {}

    async def body(self) -> bytes:
        return self._body


def mention(**event) -> dict:
    base = {"type": "app_mention", "channel": "C1", "ts": "1.0", "user": "U1", "text": "hi"}
    return {"type": "event_callback", "event_id": "Ev1", "api_app_id": "A_BOT", "event": {**base, **event}}


@pytest.fixture
def events():
    bot = BotConfig(bot_id="bot-a", bot_token="xoxb-test", signing_secret=b"secret", settings=BotSettings(app_id="A_BOT"))
    with (
        patch("receiver.app._resolve_bot", autospec=True, return_value=bot),
        patch("receiver.app.verify_slack_signature", autospec=True, return_value=True),
        patch("receiver.app.already_seen", autospec=True, return_value=False),
        # Not autospecced: reading attributes of the module's rq Queue opens a Redis connection.
        patch("receiver.app.queue", MagicMock(spec_set=["enqueue"])) as queue,
    ):
        yield queue


def test_a_mention_from_a_user_is_enqueued_for_the_bot(events):
    asyncio.run(app.slack_events(FakeRequest(mention())))

    assert events.enqueue.call_args.kwargs["bot_id"] == "bot-a"


def test_a_linear_credential_is_never_put_on_the_queue(events):
    asyncio.run(app.slack_events(FakeRequest(mention(text="<@UBOT> use lin_api_abcDEF123456"))))

    assert events.enqueue.call_args.kwargs["text"] == "<@UBOT> use [Linear credential removed]"


def test_an_event_posted_by_the_bots_own_slack_app_is_ignored(events):
    asyncio.run(app.slack_events(FakeRequest(mention(app_id="A_BOT"))))

    events.enqueue.assert_not_called()


def test_an_event_from_another_slack_app_is_not_taken_for_the_bots_own(events):
    asyncio.run(app.slack_events(FakeRequest(mention(app_id="A_OTHER"))))

    events.enqueue.assert_called_once()
