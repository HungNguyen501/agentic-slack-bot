import pytest

from bots.core.errors import BotNotFoundError
from bots.core.models import BotConfig, ThinkingAnimation
from bots.core.service import BotSettingsService


class FakeBotRepository:
    def __init__(self, bot: BotConfig | None) -> None:
        self.bot = bot
        self.writes: list[tuple[str, str | None, bool | None]] = []
        self.before_write = None  # a callable run between a read and the write that follows it, to simulate another admin's change

    def get_by_app_id(self, app_id: str) -> BotConfig | None:
        return self.bot

    def get_by_id(self, bot_id: str) -> BotConfig:
        if self.bot is None or self.bot.bot_id != bot_id:
            raise BotNotFoundError(bot_id)
        return self.bot

    def update_thinking_animation(self, bot_id: str, emoji: str | None, enabled: bool | None) -> ThinkingAnimation:
        if self.before_write:
            self.before_write()
        bot = self.get_by_id(bot_id)
        bot.thinking_emoji = bot.thinking_emoji if emoji is None else emoji
        bot.thinking_enabled = bot.thinking_enabled if enabled is None else enabled
        self.writes.append((bot_id, emoji, enabled))
        return ThinkingAnimation(bot.thinking_emoji, bot.thinking_enabled)


@pytest.fixture
def bot() -> BotConfig:
    return BotConfig(bot_id="bot-a", bot_token="xoxb-test", signing_secret=b"secret")


@pytest.fixture
def repository(bot) -> FakeBotRepository:
    return FakeBotRepository(bot)


@pytest.fixture
def service(repository) -> BotSettingsService:
    return BotSettingsService(repository)
