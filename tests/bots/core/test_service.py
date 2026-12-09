import pytest

from bots.core.configs import BotsConfigs
from bots.core.errors import BotNotFoundError, ThinkingAnimationError
from bots.core.models import BotSettingsChange, ThinkingAnimation, ThinkingChange


def test_a_new_bot_animates_the_default_emoji(service, bot):
    assert service.get_thinking_animation(bot.bot_id) == ThinkingAnimation(BotsConfigs.DEFAULT_THINKING_EMOJI, True)


def test_changing_the_emoji_leaves_the_on_off_setting_to_the_repository(service, repository, bot):
    repository.update_settings(bot.bot_id, BotSettingsChange(ThinkingChange(":eyes:", False)))

    result = service.update_thinking_animation(bot.bot_id, "hourglass", None, False)

    assert result == ThinkingAnimation(":hourglass:", False)
    assert repository.writes[-1] == ("bot-a", BotSettingsChange(ThinkingChange(emoji=":hourglass:")))


def test_turning_it_off_leaves_the_emoji_to_the_repository(service, repository, bot):
    result = service.update_thinking_animation(bot.bot_id, None, False, False)

    assert result == ThinkingAnimation(BotsConfigs.DEFAULT_THINKING_EMOJI, False)
    assert repository.writes == [("bot-a", BotSettingsChange(ThinkingChange(enabled=False)))]


def test_two_admins_changing_different_values_at_the_same_time_both_keep_their_change(service, repository, bot):
    def another_admin_turns_it_off():
        repository.before_write = None
        service.update_thinking_animation(bot.bot_id, None, False, False)

    repository.before_write = another_admin_turns_it_off

    result = service.update_thinking_animation(bot.bot_id, ":eyes:", None, False)

    assert result == ThinkingAnimation(":eyes:", False)
    assert service.get_thinking_animation(bot.bot_id) == ThinkingAnimation(":eyes:", False)


def test_reset_is_one_update_that_restores_the_defaults(service, repository, bot):
    repository.update_settings(bot.bot_id, BotSettingsChange(ThinkingChange(":eyes:", False)))
    repository.writes.clear()

    result = service.update_thinking_animation(bot.bot_id, None, None, True)

    assert result == ThinkingAnimation(BotsConfigs.DEFAULT_THINKING_EMOJI, True)
    assert repository.writes == [("bot-a", BotSettingsChange(ThinkingChange(reset=True)))]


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
