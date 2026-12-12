import pytest

from domain.bots.errors import ThinkingAnimationError
from domain.bots.thinking import normalize_emoji


@pytest.mark.parametrize(
    "raw, expected",
    [
        (":hourglass_flowing_sand:", ":hourglass_flowing_sand:"),
        ("hourglass", ":hourglass:"),
        ("  :Eyes:  ", ":eyes:"),
        (":+1:", ":+1:"),
        (":pepe-pray:", ":pepe-pray:"),
        (":eyes", ":eyes:"),
        ("x" * 40, f":{'x' * 40}:"),
    ],
)
def test_normalize_emoji_gives_the_shortcode_the_admin_meant(raw, expected):
    assert normalize_emoji(raw) == expected


@pytest.mark.parametrize("raw", ["", "   ", "🙏", "two words", ":a: :b:", "::", ":a b:", "<!channel>", "x" * 41], ids=repr)
def test_normalize_emoji_refuses_anything_that_is_not_one_shortcode(raw):
    with pytest.raises(ThinkingAnimationError, match="not a Slack emoji shortcode"):
        normalize_emoji(raw)
