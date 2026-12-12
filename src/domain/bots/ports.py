from typing import Protocol

from domain.bots.models import BotConfig, BotSettings, BotSettingsChange


class BotRepository(Protocol):
    def get_by_app_id(self, app_id: str) -> BotConfig | None:
        """The active bot for a Slack app ID, or None if there is none."""

    def get_by_id(self, bot_id: str) -> BotConfig:
        """The active bot with this id.

        Raises:
            BotNotFoundError: there is no such active bot.
        """

    def update_settings(self, bot_id: str, change: BotSettingsChange) -> BotSettings:
        """Atomically change only the values given (None leaves a value as it is) and return the bot's resulting settings.

        Two admins changing different values at once both keep their change, and a setting this version does not know is kept.

        Raises:
            BotNotFoundError: there is no such active bot.
        """


class ThinkingMessages(Protocol):
    def post(self, channel: str, thread_ts: str, text: str, token: str) -> str:
        """Post the placeholder as a reply in the thread and return its ts."""

    def update(self, channel: str, ts: str, text: str, token: str) -> None:
        """Replace the text of the placeholder.

        Raises:
            MessageRateLimitedError: the token is rate-limited; the error says how long to wait.
        """
