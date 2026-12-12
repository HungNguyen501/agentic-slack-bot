"""Use cases on a bot's own settings."""
from domain.bots.configs import BotsConfigs
from domain.bots.errors import ThinkingAnimationError
from domain.bots.models import BotSettingsChange, ThinkingAnimation, ThinkingChange
from domain.bots.ports import BotRepository
from service.bots.thinking import normalize_emoji


class BotSettingsService:
    def __init__(self, bots: BotRepository) -> None:
        self._bots = bots

    def get_thinking_animation(self, bot_id: str) -> ThinkingAnimation:
        """The animation as stored now (not the copy a running job loaded when it started)."""
        return self._bots.get_by_id(bot_id).settings.thinking

    def update_thinking_animation(self, bot_id: str, emoji: str | None, enabled: bool | None, reset: bool) -> ThinkingAnimation:
        """Change only what is given, or with `reset` restore the defaults, and return the stored result.

        What is not given is left to the repository to keep, in the same atomic update, so a concurrent change to it is not undone.

        Raises:
            ThinkingAnimationError: nothing to change, `reset` combined with a change, or an emoji that is not a Slack shortcode.
            BotNotFoundError: the bot is no longer active.
        """
        if reset and (emoji is not None or enabled is not None):
            raise ThinkingAnimationError(BotsConfigs.RESET_WITH_CHANGES)
        if not reset and emoji is None and enabled is None:
            raise ThinkingAnimationError(BotsConfigs.NOTHING_TO_CHANGE)

        change = ThinkingChange(reset=True) if reset else ThinkingChange(emoji=None if emoji is None else normalize_emoji(emoji), enabled=enabled)
        return self._bots.update_settings(bot_id, BotSettingsChange(thinking=change)).thinking
