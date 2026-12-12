"""Handing a reviewer a Databricks service-principal secret: check who may ask, reuse the cached secret or mint a new one, hand it over once."""
import json
import logging
import secrets
from datetime import UTC, datetime

from domain.access_control.errors import AccessControlRequestError
from infra.cache.redis_client import client as redis_client
from infra.clients import databricks
from infra.db.access_request_categories import channel_authorized, get_access_request_category
from infra.db.service_principal_secrets import get as get_cached_secret
from infra.db.service_principal_secrets import upsert as upsert_secret
from service.access_control import principals
from shared import crypto
from shared.configs import AgentConfigs, Configs

log = logging.getLogger("service.service_principal_secrets")


def issue_secret_link(email: str, user_id: str | None, channel: str, bot_id: str) -> str:
    """Check reviewer eligibility, generate (or reuse a cached) Databricks SP secret, and return the text with a one-time view link.

    Args:
        email: The service principal's bare email address (already checked to be well-formed).
        user_id: Slack user ID of the requester — must be in the category's reviewers list.
        channel: Slack channel ID the request was made in — must be whitelisted for the `service_principal_secret` request type.
        bot_id: The bot the request came through, for the eligibility lookup.

    Raises:
        AccessControlRequestError: the requester or channel isn't eligible, no matching service principal exists, or a lookup or
            the minting failed; the message is the reply for the requester.
    """
    _require_access(bot_id, channel, user_id)
    sp = _require_service_principal(email)

    try:
        payload = _secret_payload(email, sp, user_id)
    except Exception as exc:
        log.exception("Secret generation/retrieval failed for %s", email)
        raise AccessControlRequestError(f"Error generating a secret for `{email}`: {exc}") from exc

    token = secrets.token_urlsafe(32)
    redis_client.set(f"secret_link:{token}", json.dumps(payload), ex=AgentConfigs.SECRET_LINK_TTL_SECONDS)

    minutes = AgentConfigs.SECRET_LINK_TTL_SECONDS // 60
    return (
        f"Here's a one-time link to view the secret for `{email}`. "
        f"It can only be opened once and expires in {minutes} minutes: "
        f"{Configs.SECRET_LINK_BASE_URL}/secrets/{token}"
    )


def _require_access(bot_id: str, channel: str, user_id: str | None) -> None:
    """Refuse unless the channel is whitelisted for secret generation and the requester is one of its reviewers."""
    try:
        category = get_access_request_category(bot_id, "service_principal_secret")
    except Exception as exc:
        log.exception("Secret-generation category lookup failed")
        raise AccessControlRequestError(f"Error checking secret-generation eligibility: {exc}") from exc

    if category is None or not channel_authorized(category, channel):
        raise AccessControlRequestError(
            "Sorry, service-principal secret generation isn't available in this channel. Please reach out to your data team directly."
        )
    if user_id not in category.reviewers:
        raise AccessControlRequestError("Sorry, only configured reviewers can generate service-principal secrets.")


def _require_service_principal(email: str) -> dict:
    """The Databricks service principal for `email`, or a refusal that says how to get one."""
    try:
        sp = principals.find_service_principal_by_email(email)
    except Exception as exc:
        log.exception("Service principal lookup failed")
        raise AccessControlRequestError(f"Error looking up service principal: {exc}") from exc

    if sp is None:
        raise AccessControlRequestError(
            f"No service principal found for `{email}`. This tool only mints secrets for service principals "
            "that already exist under the `svc-<email>` naming convention created by an approved data access "
            "request — it can't create a new one. If this address needs a service principal, submit a data "
            "access request with principal type \"Service principals\" for it and get it approved first, then "
            "ask again here. If this is an existing Databricks service account for a scheduled job/pipeline "
            "rather than a GPT-user service principal, this tool doesn't apply — reach out to the data team directly."
        )
    return sp


def _secret_payload(email: str, sp: dict, user_id: str | None) -> dict:
    """The full flattened secret record: the cached one while it is active and unexpired, else a freshly minted (and cached) one."""
    cached = get_cached_secret(email)
    if cached and cached.status == "ACTIVE" and cached.dbx_expire_time > datetime.now(UTC):
        return {
            "id": cached.dbx_secret_id,
            "secret": crypto.decrypt(cached.secret_encrypted),
            "secret_hash": cached.secret_hash,
            "status": cached.status,
            "create_time": cached.dbx_create_time.isoformat(),
            "update_time": cached.dbx_update_time.isoformat(),
            "expire_time": cached.dbx_expire_time.isoformat(),
            "service_account": cached.service_account,
            "client_id": cached.client_id,
            "email": cached.email,
        }
    return _mint_payload(email, sp, user_id)


def _mint_payload(email: str, sp: dict, user_id: str | None) -> dict:
    """Mint a new secret for the service principal, cache it encrypted, and return its record."""
    raw = databricks.create_secret(sp["id"])
    service_account = sp.get("displayName", f"svc-{email}")
    client_id = sp.get("applicationId", "")
    upsert_secret(
        service_account=service_account,
        client_id=client_id,
        email=email,
        dbx_secret_id=raw["id"],
        secret_hash=raw["secret_hash"],
        secret_encrypted=crypto.encrypt(raw["secret"]),
        status=raw["status"],
        dbx_create_time=datetime.fromisoformat(raw["create_time"]),
        dbx_update_time=datetime.fromisoformat(raw["update_time"]),
        dbx_expire_time=datetime.fromisoformat(raw["expire_time"]),
        requested_by=user_id or "",
    )
    return {
        "id": raw["id"],
        "secret": raw["secret"],
        "secret_hash": raw["secret_hash"],
        "status": raw["status"],
        "create_time": raw["create_time"],
        "update_time": raw["update_time"],
        "expire_time": raw["expire_time"],
        "service_account": service_account,
        "client_id": client_id,
        "email": email,
    }
