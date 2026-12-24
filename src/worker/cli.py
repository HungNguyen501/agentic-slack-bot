"""What the operator commands (`python -m worker.<command>`) share."""
from urllib.parse import urlparse

from shared.configs import Configs


def database_label() -> str:
    """Which database is configured, without the password. The user name is needed: behind Supabase's pooler it holds the project."""
    url = urlparse(Configs.SUPABASE_DB_URL)
    return f"{url.username}@{url.hostname}{url.path}"
