import pytest

from bots.core.errors import BotNotFoundError
from bots.core.models import BotConfig
from bots.core.service import BotSettingsService


class FakeBotRepository:
    def __init__(self, bot: BotConfig | None) -> None:
        self.bot = bot
        self.writes: list[tuple[str, str, bool]] = []

    def get_by_app_id(self, app_id: str) -> BotConfig | None:
        return self.bot

    def get_by_id(self, bot_id: str) -> BotConfig:
        if self.bot is None or self.bot.bot_id != bot_id:
            raise BotNotFoundError(bot_id)
        return self.bot

    def set_thinking_animation(self, bot_id: str, emoji: str, enabled: bool) -> None:
        bot = self.get_by_id(bot_id)
        bot.thinking_emoji, bot.thinking_enabled = emoji, enabled
        self.writes.append((bot_id, emoji, enabled))


@pytest.fixture
def bot() -> BotConfig:
    return BotConfig(bot_id="bot-a", bot_token="xoxb-test", signing_secret=b"secret")


@pytest.fixture
def repository(bot) -> FakeBotRepository:
    return FakeBotRepository(bot)


@pytest.fixture
def service(repository) -> BotSettingsService:
    return BotSettingsService(repository)
