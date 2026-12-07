import pytest

from bots.core.configs import BotsConfigs
from bots.core.errors import BotNotFoundError, ThinkingAnimationError
from bots.core.models import ThinkingAnimation


def test_a_new_bot_animates_the_default_emoji(service, bot):
    assert service.get_thinking_animation(bot.bot_id) == ThinkingAnimation(BotsConfigs.DEFAULT_THINKING_EMOJI, True)


def test_changing_the_emoji_keeps_the_on_off_setting(service, repository, bot):
    repository.set_thinking_animation(bot.bot_id, ":eyes:", False)

    result = service.update_thinking_animation(bot.bot_id, "hourglass", None, False)

    assert result == ThinkingAnimation(":hourglass:", False)
    assert repository.writes[-1] == ("bot-a", ":hourglass:", False)


def test_turning_it_off_keeps_the_emoji(service, repository, bot):
    result = service.update_thinking_animation(bot.bot_id, None, False, False)

    assert result == ThinkingAnimation(BotsConfigs.DEFAULT_THINKING_EMOJI, False)
    assert repository.writes == [("bot-a", BotsConfigs.DEFAULT_THINKING_EMOJI, False)]


def test_a_change_builds_on_what_is_stored_now(service, repository, bot):
    repository.set_thinking_animation(bot.bot_id, ":new:", True)

    assert service.update_thinking_animation(bot.bot_id, None, False, False) == ThinkingAnimation(":new:", False)


def test_reset_restores_the_default_emoji_and_turns_the_animation_on(service, repository, bot):
    repository.set_thinking_animation(bot.bot_id, ":eyes:", False)

    result = service.update_thinking_animation(bot.bot_id, None, None, True)

    assert result == ThinkingAnimation(BotsConfigs.DEFAULT_THINKING_EMOJI, True)
    assert repository.writes[-1] == ("bot-a", BotsConfigs.DEFAULT_THINKING_EMOJI, True)


@pytest.mark.parametrize(
    "emoji, enabled, reset, message",
    [
        (None, None, False, "Nothing to change"),
        (":eyes:", None, True, "can't be combined"),
        (None, True, True, "can't be combined"),
        ("🙏", None, False, "not a Slack emoji"),
    ],
)
def test_a_change_that_cannot_be_made_is_refused_and_stores_nothing(service, repository, bot, emoji, enabled, reset, message):
    with pytest.raises(ThinkingAnimationError, match=message):
        service.update_thinking_animation(bot.bot_id, emoji, enabled, reset)

    assert repository.writes == []


def test_an_inactive_bot_is_reported_not_changed(service, repository, bot):
    repository.bot = None

    with pytest.raises(BotNotFoundError):
        service.update_thinking_animation(bot.bot_id, ":eyes:", None, False)
