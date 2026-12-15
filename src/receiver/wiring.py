"""Composition root of the receiver service."""
import functools

from domain.bots.ports import BotRepository
from infra.db.bots import SupabaseBotRepository
from receiver.bot_cache import CachedBotLookup


@functools.cache
def bot_repository() -> BotRepository:
    return SupabaseBotRepository()


@functools.cache
def bot_lookup() -> CachedBotLookup:
    return CachedBotLookup(bot_repository())
