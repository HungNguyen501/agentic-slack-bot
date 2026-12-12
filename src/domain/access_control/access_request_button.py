"""The "Open Form" button the worker posts and the receiver reads: its `value` payload and its blocks."""
import json

from domain.access_control.configs import AccessControlConfigs
from shared.configs import AgentConfigs


def build_form_button_value(
    request_type: str, channel: str, thread_ts: str, requester_id: str | None, reviewers: list[str], options_token: str, now: int
) -> str:
    """Serialize the request metadata carried in the "Open Form" button's `value`.

    Args:
        options_token: Names the Redis snapshot of the form's dropdown options (see `DataAccessFormService.stash_form_options`); the receiver can't read Supabase.
        now: Current unix time; both created_at and expires_at derive from it so they can't drift apart.
    """
    return json.dumps(
        {
            "request_type": request_type,
            "channel": channel,
            "thread_ts": thread_ts,
            "requester_id": requester_id,
            "reviewers": reviewers,
            "options_token": options_token,
            "created_at": now,
            "expires_at": now + AgentConfigs.ACCESS_REQUEST_BUTTON_TTL_SECONDS,
        }
    )


def build_form_blocks(button_value: str) -> list[dict]:
    """Block Kit blocks for the TTL notice plus the "Open Form" button."""
    return [
        # message_text alone is only the notification fallback once `blocks` is set —
        # Slack renders the blocks array in-channel, so the TTL notice needs its own
        # section block here or it never actually shows up next to the button.
        {"type": "section", "text": {"type": "mrkdwn", "text": AccessControlConfigs.ACCESS_REQUEST_POSTED_MESSAGE}},
        {
            "type": "actions",
            "elements": [
                {
                    "type": "button",
                    "text": {"type": "plain_text", "text": "Open Form"},
                    "action_id": "open_access_request_form",
                    "value": button_value,
                }
            ],
        },
    ]
