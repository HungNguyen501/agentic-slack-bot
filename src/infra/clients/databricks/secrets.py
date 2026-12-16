"""Databricks secret scopes: write one secret. The bot only writes (WRITE permission on the scope); it never reads a secret back."""
import re

import httpx

from domain.access_control.errors import CredentialStoreError

from .client import DatabricksConfigs, auth_headers


class SecretsConfigs:
    """How the scope write is made and which part of a refusal may be repeated."""

    TIMEOUT_SECONDS = 30.0
    # Databricks's `error_code` is an upper-case identifier; anything else in that field could carry the request, so it is not repeated.
    ERROR_CODE_RE = re.compile(r"^[A-Z0-9_]{1,64}$")


def put_secret(scope: str, key: str, value: str) -> None:
    """Create or overwrite the secret `key` in `scope`.

    Raises:
        CredentialStoreError: The write failed. The message holds only the HTTP status and Databricks's `error_code`: the request body is the
            secret, and a response body is never copied into an error, so neither can reach a log.
    """
    try:
        resp = httpx.post(
            f"{DatabricksConfigs.HOST}/api/2.0/secrets/put",
            headers={**auth_headers(), "Content-Type": "application/json"},
            json={"scope": scope, "key": key, "string_value": value},
            timeout=SecretsConfigs.TIMEOUT_SECONDS,
        )
    except httpx.HTTPError as exc:
        raise CredentialStoreError(f"{type(exc).__name__} while writing to Databricks") from None
    if resp.is_success:
        return
    code = _error_code(resp)
    raise CredentialStoreError(f"HTTP {resp.status_code}" + (f", {code}" if code else ""))


def _error_code(resp: httpx.Response) -> str | None:
    try:
        code = resp.json().get("error_code")
    except (ValueError, AttributeError):
        return None
    return code if isinstance(code, str) and SecretsConfigs.ERROR_CODE_RE.match(code) else None
