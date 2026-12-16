import threading
import time
from unittest.mock import MagicMock

from domain.bots.models import BotConfig, BotSettings
from domain.bots.ports import BotRepository
from receiver.bot_cache import CachedBotLookup


def bot(secret: bytes = b"secret") -> BotConfig:
    return BotConfig(bot_id="bot-a", bot_token="xoxb-test", signing_secret=secret, settings=BotSettings(app_id="A_BOT"))


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def lookup_with(repository, clock):
    return CachedBotLookup(repository, ttl_seconds=60.0, clock=clock, min_reload_seconds=5.0)


def test_a_bot_read_within_the_ttl_is_not_read_again():
    repository = MagicMock(spec_set=BotRepository)
    repository.get_by_app_id.return_value = bot()
    clock = Clock()
    lookup = lookup_with(repository, clock)

    first = lookup.get_by_app_id("A_BOT")
    clock.now += 59
    second = lookup.get_by_app_id("A_BOT")

    assert first is second
    repository.get_by_app_id.assert_called_once_with("A_BOT")


def test_a_bot_older_than_the_ttl_is_read_again():
    repository = MagicMock(spec_set=BotRepository)
    repository.get_by_app_id.side_effect = [bot(b"old"), bot(b"new")]
    clock = Clock()
    lookup = lookup_with(repository, clock)

    lookup.get_by_app_id("A_BOT")
    clock.now += 61

    assert lookup.get_by_app_id("A_BOT").signing_secret == b"new"


def test_a_missing_bot_is_not_remembered_so_one_added_later_is_seen_at_once():
    repository = MagicMock(spec_set=BotRepository)
    repository.get_by_app_id.side_effect = [None, bot()]
    lookup = lookup_with(repository, Clock())

    assert lookup.get_by_app_id("A_BOT") is None
    assert lookup.get_by_app_id("A_BOT") is not None


def test_reload_replaces_what_is_remembered_whatever_its_age():
    repository = MagicMock(spec_set=BotRepository)
    repository.get_by_app_id.side_effect = [bot(b"old"), bot(b"rotated")]
    clock = Clock()
    lookup = lookup_with(repository, clock)
    lookup.get_by_app_id("A_BOT")
    clock.now += 6

    assert lookup.reload("A_BOT").signing_secret == b"rotated"
    assert lookup.get_by_app_id("A_BOT").signing_secret == b"rotated"
    assert repository.get_by_app_id.call_count == 2


def test_reload_forgets_a_bot_that_was_deactivated():
    repository = MagicMock(spec_set=BotRepository)
    repository.get_by_app_id.side_effect = [bot(), None, None]
    clock = Clock()
    lookup = lookup_with(repository, clock)
    lookup.get_by_app_id("A_BOT")
    clock.now += 6

    assert lookup.reload("A_BOT") is None
    assert lookup.get_by_app_id("A_BOT") is None


def test_a_bot_read_a_moment_ago_is_not_read_again_by_reload_so_forged_requests_cannot_force_a_query_each():
    repository = MagicMock(spec_set=BotRepository)
    repository.get_by_app_id.return_value = bot()
    clock = Clock()
    lookup = lookup_with(repository, clock)
    lookup.get_by_app_id("A_BOT")

    clock.now += 4
    again = lookup.reload("A_BOT")
    clock.now += 2
    later = lookup.reload("A_BOT")

    assert again is not None and later is not None
    assert repository.get_by_app_id.call_count == 2


def test_concurrent_callers_share_one_read_and_the_later_never_overwrites_the_earlier():
    reading = threading.Event()
    release = threading.Event()
    calls = []

    def slow_read(app_id):
        calls.append(app_id)
        reading.set()
        release.wait(5)
        return bot(b"fresh")

    repository = MagicMock(spec_set=BotRepository)
    repository.get_by_app_id.side_effect = slow_read
    lookup = CachedBotLookup(repository, ttl_seconds=60.0, clock=time.monotonic, min_reload_seconds=0.0)
    results = []

    first = threading.Thread(target=lambda: results.append(lookup.get_by_app_id("A_BOT")))
    first.start()
    assert reading.wait(5)
    second = threading.Thread(target=lambda: results.append(lookup.get_by_app_id("A_BOT")))
    second.start()
    time.sleep(0.05)
    release.set()
    first.join(5)
    second.join(5)

    assert calls == ["A_BOT"]
    assert [r.signing_secret for r in results] == [b"fresh", b"fresh"]
