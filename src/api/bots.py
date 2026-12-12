"""Bot settings tool handlers: get_thinking_animation and update_thinking_animation (both admin-only, enforced in dispatch)."""
import logging

from domain.bots.errors import BotNotFoundError, ThinkingAnimationError
from domain.bots.models import BotConfig, ThinkingAnimation
from service.bots.settings import BotSettingsService

log = logging.getLogger("bots.tools")


def _describe(animation: ThinkingAnimation) -> str:
    if animation.enabled:
        return f"The thinking animation is on and uses {animation.emoji}: the placeholder shows more of it as the wait goes on."
    return f"The thinking animation is off: while I work, the placeholder stays a single {animation.emoji}."


def _update_thinking_animation(args: dict, user_id: str | None, bot: BotConfig, service: BotSettingsService) -> str:
    emoji, enabled, reset = args.get("emoji"), args.get("enabled"), args.get("reset")
    if emoji is not None and not isinstance(emoji, str):
        return "`emoji` must be text, the name of a Slack emoji such as `:eyes:`."
    if enabled is not None and not isinstance(enabled, bool):
        return "`enabled` must be true or false."
    if reset is not None and not isinstance(reset, bool):
        return "`reset` must be true or false."

    animation = service.update_thinking_animation(bot.bot_id, emoji, enabled, reset is True)
    log.info("Thinking animation of bot %s set to %s, enabled=%s by %s", bot.bot_id, animation.emoji, animation.enabled, user_id)
    return f"Saved. {_describe(animation)} It applies from the next request."


def dispatch_bot_settings_tool(name: str, args: dict, user_id: str | None, bot: BotConfig, service: BotSettingsService) -> str:
    """Run one bot settings tool and return the text to hand back to the LLM: a summary, a refusal or an error message."""
    try:
        if name == "get_thinking_animation":
            return _describe(service.get_thinking_animation(bot.bot_id))
        if name == "update_thinking_animation":
            return _update_thinking_animation(args, user_id, bot, service)
    except ThinkingAnimationError as exc:
        return str(exc)
    except BotNotFoundError:
        return "This bot is no longer active, so its settings can't be changed."
    except Exception as exc:
        log.exception("Bot settings tool %s failed", name)
        return f"Error executing {name}: {exc}"

    return f"Unknown bot settings tool: {name}"
