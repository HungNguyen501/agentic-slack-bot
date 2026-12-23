"""Linear: find out which workspace a credential opens, which also proves that it works."""
import httpx

from domain.mcp.linear.configs import LinearConfigs
from domain.mcp.errors import McpError
from domain.mcp.models import Workspace


def _post(url: str, **kwargs) -> dict:
    """POST and return the JSON object. An error names only the status: a request or response body could hold the credential."""
    try:
        response = httpx.post(url, timeout=LinearConfigs.HTTP_TIMEOUT_SECONDS, **kwargs)
        response.raise_for_status()
        body = response.json()
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        if status == 429 or status >= 500:
            raise McpError(f"Linear is unavailable or rate limiting (HTTP {status}); try again.") from None
        raise McpError(f"Linear refused the credential (HTTP {status}).") from None
    except (httpx.HTTPError, ValueError) as exc:
        raise McpError(f"Could not reach Linear ({type(exc).__name__}).") from None
    if not isinstance(body, dict):
        raise McpError("Linear sent an unexpected answer.")
    return body


def _is_text(value: object) -> bool:
    return isinstance(value, str) and bool(value)


def workspace_for_api_key(api_key: str) -> Workspace:
    # A personal API key goes in Authorization as it is, without "Bearer".
    return _workspace(api_key)


def request_token(client_id: str, client_secret: str, scopes: tuple[str, ...]) -> tuple[str, int]:
    """Return an app access token and the seconds it lasts."""
    answer = _post(
        LinearConfigs.TOKEN_URL,
        data={"grant_type": "client_credentials", "client_id": client_id, "client_secret": client_secret, "scope": ",".join(scopes)},
    )
    token, lifetime = answer.get("access_token"), answer.get("expires_in")
    if not _is_text(token):
        raise McpError("Linear returned no access token.")
    # A lifetime it does not state is taken as none, so the token is not reused.
    return token, lifetime if isinstance(lifetime, int) else 0


def workspace_for_client_credentials(client_id: str, client_secret: str, scopes: tuple[str, ...]) -> Workspace:
    token, _ = request_token(client_id, client_secret, scopes)
    return _workspace(f"Bearer {token}")


def _workspace(authorization: str) -> Workspace:
    answer = _post(LinearConfigs.GRAPHQL_URL, json={"query": "{ organization { id name } }"}, headers={"Authorization": authorization})
    data = answer.get("data")
    organization = data.get("organization") if isinstance(data, dict) else None
    if not (isinstance(organization, dict) and _is_text(organization.get("id")) and _is_text(organization.get("name"))):
        raise McpError("Linear did not say which workspace the credential belongs to.")
    return Workspace(organization["id"], organization["name"])
