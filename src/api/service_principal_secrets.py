"""Service-principal secret generation tool handler — checks the argument and hands it to the secret service."""
from domain.access_control.configs import AccessControlConfigs
from domain.access_control.errors import AccessControlRequestError
from domain.bots.models import BotConfig
from service.service_principal_secrets import issue_secret_link


def dispatch_secret_generation_tool(args: dict, user_id: str | None, channel: str, bot: BotConfig) -> str:
    """Check reviewer eligibility, generate (or reuse a cached) Databricks SP secret, and return a one-time view link.

    Args:
        args: Parsed JSON arguments from the LLM tool call; expects "service_account" (bare email).
        user_id: Slack user ID of the requester — must be in the category's reviewers list.
        channel: Slack channel ID the request was made in — must be whitelisted for this request_type.
        bot: Per-bot config carrying bot_id (for the eligibility lookup).

    Returns:
        A message containing a one-time secret-view link, or a polite refusal string if the
        requester/channel isn't eligible or no matching service principal exists.
    """
    email = args.get("service_account", "").strip()
    if not AccessControlConfigs.EMAIL_PATTERN.match(email):
        return f"`{email}` doesn't look like a valid email address. Please provide the service principal's email."

    try:
        return issue_secret_link(email, user_id, channel, bot.bot_id)
    except AccessControlRequestError as exc:
        return str(exc)
