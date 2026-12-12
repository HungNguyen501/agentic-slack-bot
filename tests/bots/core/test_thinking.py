import time
from types import SimpleNamespace

import pytest

from bots.core.configs import BotsConfigs
from bots.core.errors import MessageRateLimitedError, ThinkingAnimationError
from bots.core.models import BotConfig, BotSettings, ThinkingAnimation
from bots.core.thinking import ThinkingService, normalize_emoji


@pytest.mark.parametrize(
    "raw, expected",
    [
        (":hourglass_flowing_sand:", ":hourglass_flowing_sand:"),
        ("hourglass", ":hourglass:"),
        ("  :Eyes:  ", ":eyes:"),
        (":+1:", ":+1:"),
        (":pepe-pray:", ":pepe-pray:"),
        (":eyes", ":eyes:"),
        ("x" * 40, f":{'x' * 40}:"),
    ],
)
def test_normalize_emoji_gives_the_shortcode_the_admin_meant(raw, expected):
    assert normalize_emoji(raw) == expected


@pytest.mark.parametrize("raw", ["", "   ", "🙏", "two words", ":a: :b:", "::", ":a b:", "<!channel>", "x" * 41], ids=repr)
def test_normalize_emoji_refuses_anything_that_is_not_one_shortcode(raw):
    with pytest.raises(ThinkingAnimationError, match="not a Slack emoji shortcode"):
        normalize_emoji(raw)


@pytest.fixture
def fast_animation(monkeypatch):
    monkeypatch.setattr(BotsConfigs, "THINKING_INTERVAL_SECONDS", 0)
    monkeypatch.setattr(BotsConfigs, "MIN_GLOBAL_UPDATE_GAP_SECONDS", 0)


def wait_until(condition, timeout=2.0):
    deadline = time.monotonic() + timeout
    while not condition() and time.monotonic() < deadline:
        time.sleep(0.001)
    assert condition()


def bot_with(emoji=":eyes:", enabled=True) -> BotConfig:
    return BotConfig(bot_id="bot-a", bot_token="xoxb-test", signing_secret=b"secret", settings=BotSettings(ThinkingAnimation(emoji, enabled)))


def test_start_posts_the_bots_emoji_in_the_thread_and_returns_its_ts(messages, fast_animation):
    placeholder = ThinkingService(messages).start("C1", "1.0", bot_with(":hourglass:"))
    placeholder.stop()

    assert messages.posted == [("C1", "1.0", ":hourglass:", "xoxb-test")]
    assert placeholder.ts == "placeholder-ts"


def test_the_animation_grows_by_one_of_the_bots_emoji_each_tick(messages, fast_animation):
    placeholder = ThinkingService(messages).start("C1", "1.0", bot_with(":eyes:"))
    wait_until(lambda: len(messages.updates) >= 3)
    placeholder.stop()

    assert [text for *_, text, _ in messages.updates[:3]] == [":eyes:", ":eyes: :eyes:", ":eyes: :eyes: :eyes:"]
    assert all(update[:2] == ("C1", "placeholder-ts") and update[3] == "xoxb-test" for update in messages.updates)


def test_with_the_animation_off_the_placeholder_stays_static_and_stop_is_harmless(messages):
    placeholder = ThinkingService(messages).start("C1", "1.0", bot_with(":eyes:", enabled=False))
    placeholder.stop()

    assert messages.posted == [("C1", "1.0", ":eyes:", "xoxb-test")]
    assert messages.updates == []
    assert placeholder.animation is None


def test_stop_returns_only_after_the_last_frame_is_sent(messages, fast_animation):
    placeholder = ThinkingService(messages).start("C1", "1.0", bot_with())
    wait_until(lambda: len(messages.updates) >= 1)
    placeholder.stop()
    frames = len(messages.updates)
    time.sleep(0.05)

    assert len(messages.updates) == frames


def test_two_frames_closer_than_the_gap_send_only_the_first(messages, monkeypatch):
    monkeypatch.setattr(BotsConfigs, "MIN_GLOBAL_UPDATE_GAP_SECONDS", 1000)
    service = ThinkingService(messages)

    service._update_throttled("C1", "1.0", "a", "xoxb-test")
    service._update_throttled("C2", "2.0", "b", "xoxb-test")

    assert [update[2] for update in messages.updates] == ["a"]


def test_the_first_frame_is_sent_even_when_the_clock_is_younger_than_the_gap(messages, monkeypatch):
    monkeypatch.setattr("bots.core.thinking.time", SimpleNamespace(monotonic=lambda: 0.5))

    ThinkingService(messages)._update_throttled("C1", "1.0", "a", "xoxb-test")

    assert len(messages.updates) == 1


def test_the_throttle_is_shared_by_every_conversation_of_one_service(messages, monkeypatch, fast_animation):
    monkeypatch.setattr(BotsConfigs, "MIN_GLOBAL_UPDATE_GAP_SECONDS", 1000)
    service = ThinkingService(messages)
    first = service.start("C1", "1.0", bot_with())
    second = service.start("C2", "2.0", bot_with())
    wait_until(lambda: len(messages.updates) >= 1)
    first.stop()
    second.stop()

    assert len(messages.updates) == 1


def test_a_rate_limited_frame_backs_off_and_the_animation_goes_on(messages, fast_animation):
    messages.update_errors = [MessageRateLimitedError(0)]
    placeholder = ThinkingService(messages).start("C1", "1.0", bot_with())
    wait_until(lambda: len(messages.updates) >= 3)
    placeholder.stop()

    assert len(messages.updates) >= 3


def test_any_other_failure_ends_the_animation_without_raising(messages, fast_animation):
    messages.update_errors = [RuntimeError("boom")]
    placeholder = ThinkingService(messages).start("C1", "1.0", bot_with())
    wait_until(lambda: len(messages.updates) >= 1)
    placeholder.animation.join(timeout=2)

    assert not placeholder.animation.is_alive()
    placeholder.stop()
    assert len(messages.updates) == 1
