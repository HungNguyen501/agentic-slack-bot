"""The pure rule for a thinking-animation emoji."""
from bots.core.configs import BotsConfigs
from bots.core.errors import ThinkingAnimationError


def normalize_emoji(raw: str) -> str:
    """The shortcode an admin meant (`hourglass`, `:Hourglass:` and ` :hourglass: ` all give `:hourglass:`).

    Raises:
        ThinkingAnimationError: the text is not a Slack emoji shortcode.
    """
    candidate = f":{raw.strip().lower().strip(':')}:"
    if not BotsConfigs.THINKING_EMOJI_RE.fullmatch(candidate):
        raise ThinkingAnimationError(BotsConfigs.EMOJI_REFUSED.format(emoji=raw.strip()[:50]))
    return candidate
