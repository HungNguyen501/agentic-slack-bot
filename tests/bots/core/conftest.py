from dataclasses import replace

import pytest

from bots.core.errors import BotNotFoundError
from bots.core.models import BotConfig, BotSettings, BotSettingsChange, ThinkingAnimation
from bots.core.service import BotSettingsService


class FakeBotRepository:
    def __init__(self, bot: BotConfig | None) -> None:
        self.bot = bot
        self.writes: list[tuple[str, BotSettingsChange]] = []
        self.before_write = None  # a callable run between a read and the write that follows it, to simulate another admin's change

    def get_by_app_id(self, app_id: str) -> BotConfig | None:
        return self.bot

    def get_by_id(self, bot_id: str) -> BotConfig:
        if self.bot is None or self.bot.bot_id != bot_id:
            raise BotNotFoundError(bot_id)
        return self.bot

    def update_settings(self, bot_id: str, change: BotSettingsChange) -> BotSettings:
        if self.before_write:
            self.before_write()
        bot = self.get_by_id(bot_id)
        thinking = bot.settings.thinking
        if change.thinking is not None:
            if change.thinking.reset:
                thinking = ThinkingAnimation()
            else:
                thinking = ThinkingAnimation(
                    thinking.emoji if change.thinking.emoji is None else change.thinking.emoji,
                    thinking.enabled if change.thinking.enabled is None else change.thinking.enabled,
                )
        bot.settings = replace(bot.settings, thinking=thinking)
        self.writes.append((bot_id, change))
        return bot.settings


@pytest.fixture
def bot() -> BotConfig:
    return BotConfig(bot_id="bot-a", bot_token="xoxb-test", signing_secret=b"secret")


@pytest.fixture
def repository(bot) -> FakeBotRepository:
    return FakeBotRepository(bot)


@pytest.fixture
def service(repository) -> BotSettingsService:
    return BotSettingsService(repository)
