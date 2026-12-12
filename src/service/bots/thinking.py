"""The thinking placeholder a bot posts while the agent works: the emoji rule, and posting and animating it."""
import logging
import threading
import time
from dataclasses import dataclass

from domain.bots.configs import BotsConfigs
from domain.bots.errors import MessageRateLimitedError, ThinkingAnimationError
from domain.bots.models import BotConfig
from domain.bots.ports import ThinkingMessages

log = logging.getLogger("bots.thinking")


def normalize_emoji(raw: str) -> str:
    """The shortcode an admin meant (`hourglass`, `:Hourglass:` and ` :hourglass: ` all give `:hourglass:`).

    Raises:
        ThinkingAnimationError: the text is not a Slack emoji shortcode.
    """
    candidate = f":{raw.strip().lower().strip(':')}:"
    if not BotsConfigs.THINKING_EMOJI_RE.fullmatch(candidate):
        raise ThinkingAnimationError(BotsConfigs.EMOJI_REFUSED.format(emoji=raw.strip()[:50]))
    return candidate


@dataclass(frozen=True)
class ThinkingPlaceholder:
    """A placeholder that was posted, with the animation that may be running on it.

    Attributes:
        ts: The placeholder message's timestamp.
    """

    ts: str
    stop_animation: threading.Event
    animation: threading.Thread | None

    def stop(self) -> None:
        """End the animation and wait for it, so no frame still in flight lands after (and clobbers) what the caller writes next."""
        self.stop_animation.set()
        if self.animation:
            self.animation.join()


class ThinkingService:
    """Posts a bot's thinking placeholder and animates it. Build one per process: the update throttle lives on the instance."""

    def __init__(self, messages: ThinkingMessages) -> None:
        self._messages = messages
        self._throttle_lock = threading.Lock()
        self._last_update = float("-inf")  # `time.monotonic()` can be smaller than the gap soon after boot, which would drop the first frame

    def start(self, channel: str, thread_ts: str, bot: BotConfig) -> ThinkingPlaceholder:
        """Post the bot's placeholder in the thread and, unless an admin turned the animation off, start animating it."""
        thinking = bot.settings.thinking
        ts = self._messages.post(channel, thread_ts, thinking.emoji, bot.bot_token)
        stop_animation = threading.Event()
        if not thinking.enabled:
            return ThinkingPlaceholder(ts, stop_animation, None)
        animation = threading.Thread(target=self._animate, args=(channel, ts, bot.bot_token, stop_animation, thinking.emoji), daemon=True)
        animation.start()
        return ThinkingPlaceholder(ts, stop_animation, animation)

    def _animate(self, channel: str, ts: str, token: str, stop_event: threading.Event, emoji: str) -> None:
        """Grow the placeholder by one `emoji` every interval until `stop_event` is set.

        Runs on its own thread alongside the (potentially slow) agent loop so the user sees the bot visibly working. `stop_event.wait()` is
        the sleep too, so setting the event ends the loop at once.
        """
        frame = 0
        while not stop_event.wait(BotsConfigs.THINKING_INTERVAL_SECONDS):
            frame += 1
            try:
                self._update_throttled(channel, ts, " ".join([emoji] * frame), token)
            except MessageRateLimitedError as exc:
                # Rate-limited despite the throttle (other traffic on this token): back off for as long as Slack says, then keep animating.
                log.warning("Thinking-animation rate-limited; backing off %.1fs", exc.retry_after)
                stop_event.wait(exc.retry_after)
            except Exception:
                log.exception("Thinking-animation update failed")
                return

    def _update_throttled(self, channel: str, ts: str, text: str, token: str) -> None:
        """Send one frame, dropping it (not queuing it) when another thread just updated: the animation is decorative, so a dropped frame
        only means this conversation does not advance this tick."""
        with self._throttle_lock:
            now = time.monotonic()
            if now - self._last_update < BotsConfigs.MIN_GLOBAL_UPDATE_GAP_SECONDS:
                return
            self._last_update = now
        self._messages.update(channel, ts, text, token)
