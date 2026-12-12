"""Data access request tool handler — hands the request to the form service and turns its outcome into the reply."""
from domain.access_control.configs import AccessControlConfigs
from domain.access_control.errors import AccessControlRequestError
from domain.bots.models import BotConfig
from service.access_control.request_form import DataAccessFormService


def dispatch_data_access_tool(args: dict, user_id: str | None, channel: str, thread_ts: str, bot: BotConfig, form: DataAccessFormService) -> str:
    """Check eligibility for a data access request and, if allowed, post an interactive form button.

    Args:
        args: Parsed JSON arguments from the LLM tool call; expects "request_type".
        user_id: Slack user ID of the requester, carried through to the form submission.
        channel: Slack channel ID the request was made in — must be whitelisted for this request_type.
        thread_ts: Thread timestamp to post the form button into.
        bot: Per-bot config carrying bot_id (for the eligibility lookup) and bot_token (to post to Slack).
        form: The use case that checks the channel and posts the button.

    Returns:
        A confirmation string once the form button is posted, or a polite refusal string if this
        request_type isn't configured or isn't allowed in this channel.
    """
    try:
        form.open_form(bot, args.get("request_type", ""), channel, thread_ts, user_id)
    except AccessControlRequestError as exc:
        return str(exc)
    return AccessControlConfigs.ACCESS_REQUEST_POSTED_MESSAGE
