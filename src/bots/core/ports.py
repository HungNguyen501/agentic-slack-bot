from typing import Protocol

from bots.core.models import BotConfig, ThinkingAnimation


class BotRepository(Protocol):
    def get_by_app_id(self, app_id: str) -> BotConfig | None:
        """The active bot for a Slack app ID, or None if there is none."""

    def get_by_id(self, bot_id: str) -> BotConfig:
        """The active bot with this id.

        Raises:
            BotNotFoundError: there is no such active bot.
        """

    def update_thinking_animation(self, bot_id: str, emoji: str | None, enabled: bool | None) -> ThinkingAnimation:
        """Atomically change only the values given (None leaves a value as it is) and return the bot's resulting animation.

        Two admins changing different values at once both keep their change.

        Raises:
            BotNotFoundError: there is no such active bot.
        """
