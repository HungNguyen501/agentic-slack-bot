"""Slack webhook receiver — verify signatures, deduplicate events, enqueue work."""
import asyncio
import hashlib
import hmac
import json
import logging
import time
from urllib.parse import parse_qs

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import PlainTextResponse
from redis import Redis
from redis.backoff import NoBackoff
from redis.exceptions import RedisError
from redis.retry import Retry as RedisRetry
from rq import Queue, Retry

from api.access_request_view import build_access_request_view, validate_submission
from domain.access_control.access_request_options import FormOptions, options_redis_key
from domain.bots.models import BotConfig
from infra.clients import slack
from receiver import wiring
from shared.configs import Configs

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("receiver")


class ReceiverConfigs:
    """Deadlines of the webhook handlers."""

    # Slack gives the receiver about 3 s from a button click to call views.open, so the form-options lookup gets a hard
    # overall deadline well inside that. Its own client: socket timeouts and no retries (which would add to the delay) so
    # the thread stops with the deadline instead of lingering; the shared client below keeps its defaults.
    FORM_OPTIONS_DEADLINE_SECONDS = 1.0


form_redis = Redis.from_url(
    Configs.REDIS_URL,
    socket_timeout=ReceiverConfigs.FORM_OPTIONS_DEADLINE_SECONDS,
    socket_connect_timeout=ReceiverConfigs.FORM_OPTIONS_DEADLINE_SECONDS,
    retry=RedisRetry(NoBackoff(), 0),
)
redis_conn = Redis.from_url(Configs.REDIS_URL)
queue = Queue(name="slack_events", connection=redis_conn)

app = FastAPI()


def verify_slack_signature(secret: bytes, timestamp: str, signature: str, body: bytes) -> bool:
    """Return True if the HMAC-SHA256 signature is valid and the request is within 5 minutes.

    Args:
        secret: bot signing secret. timestamp: X-Slack-Request-Timestamp.
        signature: X-Slack-Signature (v0=hex). body: raw request bytes.
    """
    try:
        ts = int(timestamp)
    except (ValueError, TypeError):
        return False

    if abs(time.time() - ts) > 300:
        return False

    basestring = b"v0:" + timestamp.encode() + b":" + body
    expected = "v0=" + hmac.new(secret, basestring, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)


def already_seen(event_id: str) -> bool:
    """Return True if this event_id was already processed (atomic Redis SET NX).

    Args:
        event_id: Slack event_id from the event_callback payload.
    """
    was_new = redis_conn.set(f"seen:{event_id}", "1", nx=True, ex=600)
    return not was_new


def _resolve_bot(payload: dict, *, reload: bool = False) -> BotConfig:
    """Return the bot config for this Slack app; raises HTTPException if not found.

    Args:
        payload: parsed Slack event payload containing api_app_id.
        reload: read the bot from the database even if it is remembered (see `receiver.bot_cache`).
    """
    app_id = payload.get("api_app_id")
    if app_id:
        lookup = wiring.bot_lookup()
        bot = lookup.reload(app_id) if reload else lookup.get_by_app_id(app_id)
        if bot:
            return bot
    raise HTTPException(status_code=500, detail=f"No active bot configured for app {app_id!r}")


async def _verified_bot(payload: dict, body: bytes, timestamp: str, signature: str) -> BotConfig:
    """The bot a Slack request is for, once its signature checks out.

    The lookup is a database query, so it runs off the event loop (a slow one would hold up every other request, health checks included).
    A remembered bot whose signing secret no longer matches is read again before the request is refused: the secret may have been rotated.

    Raises:
        HTTPException: no active bot for the app (500), or the signature is wrong (401).
    """
    bot = await asyncio.to_thread(_resolve_bot, payload)
    if verify_slack_signature(bot.signing_secret, timestamp, signature, body):
        return bot
    bot = await asyncio.to_thread(_resolve_bot, payload, reload=True)
    if verify_slack_signature(bot.signing_secret, timestamp, signature, body):
        return bot
    log.warning("Invalid Slack signature for bot_id=%s", bot.bot_id)
    raise HTTPException(status_code=401, detail="Invalid signature")


@app.post("/slack/events")
async def slack_events(request: Request) -> dict:
    """Verify signature, deduplicate, and enqueue app_mention events.

    Args:
        request: incoming FastAPI request with raw Slack event payload.
    """
    body = await request.body()
    timestamp = request.headers.get("X-Slack-Request-Timestamp", "")
    signature = request.headers.get("X-Slack-Signature", "")

    # Parse first to resolve which bot (and therefore which signing secret) owns this event.
    payload = json.loads(body)

    if payload.get("type") == "url_verification":
        return {"challenge": payload["challenge"]}

    bot = await _verified_bot(payload, body, timestamp, signature)

    if payload.get("type") == "event_callback":
        event_id = payload.get("event_id")
        event = payload.get("event", {})

        if event_id and already_seen(event_id):
            log.info("Duplicate event %s — skipped", event_id)
            return {"ok": True}

        if event.get("app_id") == bot.settings.app_id or event.get("subtype") == "bot_message":
            return {"ok": True}

        if event.get("type") == "app_mention":
            job = queue.enqueue(
                "worker.tasks.reply_to_mention",
                channel=event["channel"],
                thread_ts=event.get("thread_ts") or event["ts"],
                user=event.get("user"),
                text=event.get("text", ""),
                bot_id=bot.bot_id,
                # A channel analysis reads several pages with a model call between them and can take minutes.
                job_timeout=600,
                retry=Retry(max=3, interval=[10, 30, 60]),
            )
            log.info("Enqueued job %s for event %s (bot_id=%s)", job.id, event_id, bot.bot_id)

    return {"ok": True}


def _extract_view_submission_fields(view: dict) -> dict:
    """Flatten a Slack view's state.values into a plain {block_id: value} dict.

    Args:
        view: The "view" object from a view_submission payload.

    Returns:
        Dict mapping each input block's block_id to its submitted value — a string for
        plain_text_input/static_select, or a list of strings for multi_static_select.
    """
    fields = {}
    for block_id, actions in view.get("state", {}).get("values", {}).items():
        action = next(iter(actions.values()))
        if "selected_option" in action:
            fields[block_id] = (action["selected_option"] or {}).get("value")
        elif "selected_options" in action:
            fields[block_id] = [o["value"] for o in action["selected_options"]]
        else:
            fields[block_id] = action.get("value")
    return fields


class FormOptionsUnavailableError(Exception):
    """The form's options snapshot couldn't be looked up in time (Redis slow, down or unreachable)."""


def _load_form_options(button_value: dict) -> FormOptions | None:
    """The form's dropdown options for a clicked button, or None if there is no usable snapshot.

    The worker snapshotted them into Redis when it posted the button (the receiver reads no Supabase). A button from
    before that existed, one whose snapshot expired, and one whose snapshot this code can't read all count as expired.

    Raises:
        RedisError: Redis can't be reached or answers too slowly.
    """
    token = button_value.get("options_token")
    raw = form_redis.get(options_redis_key(token)) if token else None
    if raw is None:
        return None
    try:
        return FormOptions.from_json(raw)
    except ValueError:
        log.warning("Unreadable form options snapshot for token %s", token)
        return None


async def _form_options_within_deadline(button_value: dict) -> FormOptions | None:
    """`_load_form_options` off the event loop and bounded by an overall deadline.

    Raises:
        FormOptionsUnavailableError: the lookup failed or ran past the deadline.
    """
    try:
        return await asyncio.wait_for(asyncio.to_thread(_load_form_options, button_value), timeout=ReceiverConfigs.FORM_OPTIONS_DEADLINE_SECONDS)
    except (TimeoutError, RedisError) as exc:
        raise FormOptionsUnavailableError(str(exc) or type(exc).__name__) from exc


@app.post("/slack/interactivity")
async def slack_interactivity(request: Request) -> dict:
    """Verify signature and handle Slack interactive payloads (block_actions, view_submission).

    Args:
        request: incoming FastAPI request with a form-urlencoded `payload` field.
    """
    started = time.monotonic()
    body = await request.body()
    timestamp = request.headers.get("X-Slack-Request-Timestamp", "")
    signature = request.headers.get("X-Slack-Signature", "")

    form = parse_qs(body.decode())
    payload = json.loads(form["payload"][0])
    bot = await _verified_bot(payload, body, timestamp, signature)

    payload_type = payload.get("type")

    if payload_type == "block_actions":
        action = payload["actions"][0]
        if action.get("action_id") == "open_access_request_form":
            value = json.loads(action["value"])
            # Missing expires_at means this button was posted before the TTL feature shipped —
            # default to 0 (always in the past) so those old buttons are refused, not grandfathered in.
            expired = time.time() > value.get("expires_at", 0)
            try:
                options = None if expired else await _form_options_within_deadline(value)
            except FormOptionsUnavailableError as exc:
                # Don't enqueue the "button expired" notice either: Redis is what's failing, and the queue lives in it.
                # Acknowledge so Slack doesn't retry; the user can click again.
                log.error("Could not load the form options for %s in time: %s", value.get("channel"), exc)
                return {}
            if options is None:
                queue.enqueue(
                    "worker.tasks.notify_access_request_button_expired",
                    bot_id=bot.bot_id,
                    channel=value["channel"],
                    thread_ts=value["thread_ts"],
                )
                return {}
            # The button is visible to everyone in the channel, not just whoever the form was
            # originally asked for — attribute the request to whoever actually clicked it and
            # is about to fill it out, not the requester_id baked in when the button was posted.
            value["requester_id"] = payload["user"]["id"]
            # views.open must be called within ~3s of the trigger_id being issued — the RQ
            # queue can't guarantee that latency under load, so this is called directly here
            # rather than enqueued (see architecture.md's documented exception for this route).
            view = build_access_request_view(value["request_type"], private_metadata=json.dumps(value), options=options)
            # Off the event loop too: the call is a blocking HTTPS request. The time used so far is logged because the trigger_id lives about 3 s
            # from the click, and an `expired_trigger_id` from Slack is otherwise a mystery.
            log.info("Opening the access request form %.2f s after the click reached the receiver", time.monotonic() - started)
            await asyncio.to_thread(slack.open_view, payload["trigger_id"], view, token=bot.bot_token)
        return {}

    if payload_type == "view_submission":
        view = payload.get("view", {})
        fields = _extract_view_submission_fields(view)

        errors = validate_submission(fields)
        if errors:
            return {"response_action": "errors", "errors": errors}

        metadata = json.loads(view.get("private_metadata") or "{}")
        job = queue.enqueue(
            "worker.tasks.process_data_access_submission",
            bot_id=bot.bot_id,
            channel=metadata.get("channel"),
            thread_ts=metadata.get("thread_ts"),
            requester_id=metadata.get("requester_id"),
            request_type=metadata.get("request_type"),
            reviewers=metadata.get("reviewers") or [],
            fields=fields,
            # A single SCIM listing pass alone can take 15s+ depending on workspace size,
            # even with the per-submission (not per-email) lookup fix in tasks.py — leave
            # real headroom rather than cutting it close at 30s.
            job_timeout=120,
        )
        log.info("Enqueued job %s for data access submission (bot_id=%s)", job.id, bot.bot_id)
        return {}

    return {}


@app.get("/secrets/{token}")
def view_secret(token: str) -> PlainTextResponse:
    """Render a cached service-principal secret exactly once, then discard it.

    Redis GETDEL is atomic, so a reload of the same link, a second person with the
    link, or two requests racing each other all find nothing the second time — the
    one-time-view guarantee the whole feature is built around. Third documented
    exception to "receiver does exactly two things" (see architecture.md): this route
    is opened directly in a browser by a human, not called by Slack's servers, so
    there's no Slack signature to verify here.
    """
    raw = redis_conn.getdel(f"secret_link:{token}")
    if raw is None:
        return PlainTextResponse("This link has already been used or has expired.", status_code=404)
    text = raw.decode() if isinstance(raw, bytes) else raw
    payload = json.loads(text)
    return PlainTextResponse(json.dumps(payload, indent=2))


@app.get("/healthz")
def healthz():
    """Ping Redis to confirm the connection is alive before returning 200."""
    redis_conn.ping()
    return {"ok": True}
