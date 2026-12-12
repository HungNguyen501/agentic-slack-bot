"""Composition root of the receiver service."""
import functools

from domain.bots.ports import BotRepository
from infra.db.bots import SupabaseBotRepository


@functools.cache
def bot_repository() -> BotRepository:
    return SupabaseBotRepository()
