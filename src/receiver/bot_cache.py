"""A short memory of the bot lookups the receiver makes on every request.

Each lookup is a Supabase query on a connection opened for it, and the receiver needs it before it can verify a signature, so it sits in the
way of everything Slack times: a button click has about 3 s to reach `views.open`, and from a developer machine or a distant region a
connection plus a query alone can take that long. A bot is therefore remembered for a few minutes; a signature that does not check against a
remembered bot is checked again against a fresh read (see `receiver.app._verified_bot`), which is how a rotated signing secret is picked up.
"""
import threading
import time
from collections.abc import Callable

from domain.bots.models import BotConfig
from domain.bots.ports import BotRepository


class BotCacheConfigs:
    # The longest a deactivated bot, or one whose bot token was rotated, can still be served from memory. A rotated signing secret does not wait
    # for it: the signature check fails and reloads. Only a bot that was found is remembered, so a bot added later is seen at once.
    TTL_SECONDS = 300.0
    # A bot read less than this long ago is not read again by `reload`: a request with a wrong signature (forged, or an old one replayed) would
    # otherwise cost a database query each, and a bot that was just read has nothing newer to find.
    MIN_RELOAD_SECONDS = 5.0
    # Reads of one app are serialised on one of this many locks (chosen by the app ID), so concurrent callers share one read instead of each
    # making one, and an older read can't overwrite a newer one. A fixed number: the app ID comes from a request that is not verified yet, so a
    # lock per ID would grow with every made-up one.
    LOCK_STRIPES = 16


class CachedBotLookup:
    """`BotRepository.get_by_app_id` with a memory of the bots it found, per process."""

    def __init__(
        self,
        repository: BotRepository,
        ttl_seconds: float = BotCacheConfigs.TTL_SECONDS,
        clock: Callable[[], float] = time.monotonic,
        min_reload_seconds: float = BotCacheConfigs.MIN_RELOAD_SECONDS,
    ) -> None:
        self._repository = repository
        self._ttl = ttl_seconds
        self._min_reload = min_reload_seconds
        self._clock = clock
        self._found: dict[str, tuple[float, BotConfig]] = {}
        self._locks = [threading.Lock() for _ in range(BotCacheConfigs.LOCK_STRIPES)]

    def get_by_app_id(self, app_id: str) -> BotConfig | None:
        """The active bot for a Slack app ID, from memory when it was read within the TTL."""
        remembered = self._found.get(app_id)
        if remembered is not None and self._clock() - remembered[0] < self._ttl:
            return remembered[1]
        return self.reload(app_id)

    def reload(self, app_id: str) -> BotConfig | None:
        """Read the bot again even if it is remembered (not when it was read within `MIN_RELOAD_SECONDS`, nor when another caller finished a read
        while this one waited for the lock: that read is newer than the moment this caller asked); a bot that is no longer there is forgotten."""
        asked_at = self._clock()
        with self._locks[hash(app_id) % len(self._locks)]:
            remembered = self._found.get(app_id)
            if remembered is not None and (remembered[0] >= asked_at or self._clock() - remembered[0] < self._min_reload):
                return remembered[1]
            bot = self._repository.get_by_app_id(app_id)
            if bot is None:
                self._found.pop(app_id, None)
            else:
                self._found[app_id] = (self._clock(), bot)
            return bot
