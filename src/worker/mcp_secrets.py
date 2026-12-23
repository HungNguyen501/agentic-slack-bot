"""Operator commands for MCP connections: `make mcp-secret-push / -update / -delete / -list`, `make mcp-grant / mcp-revoke`.

The secret is read from a hidden prompt, or from stdin when it is piped, never from an argument (arguments end up in the shell history and `ps`).
"""
import argparse
import getpass
import sys
import warnings
from urllib.parse import urlparse

from domain.mcp.configs import McpConfigs
from domain.mcp.errors import McpError
from service.mcp import connections, grants
from shared.configs import Configs


def _read_secret() -> str:
    if not sys.stdin.isatty():
        return sys.stdin.readline().strip()
    # When the terminal can't turn echo off, getpass only warns and then reads in the clear. The warning comes first, so raising it
    # stops before anything is typed.
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            return getpass.getpass("Secret (API key, or OAuth client secret; input hidden): ").strip()
        except getpass.GetPassWarning:
            raise McpError("This terminal can't hide what you type. Pipe the secret on stdin instead.") from None


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="mcp-secret")
    commands = parser.add_subparsers(dest="command", required=True)
    push = commands.add_parser("push")
    push.add_argument("--name", required=True)
    push.add_argument("--type", default=McpConfigs.API_KEY)
    push.add_argument("--client-id", default="")
    push.add_argument("--scopes", default="")
    commands.add_parser("update").add_argument("--name", required=True)
    delete = commands.add_parser("delete")
    delete.add_argument("--name", required=True)
    delete.add_argument("--yes", default="")
    commands.add_parser("list")
    grant = commands.add_parser("grant")
    grant.add_argument("--name", required=True)
    grant.add_argument("--bot", required=True)
    grant.add_argument("--channels", default="")
    grant.add_argument("--write", default="")
    revoke = commands.add_parser("revoke")
    revoke.add_argument("--name", required=True)
    revoke.add_argument("--bot", required=True)
    return parser


def _database() -> str:
    """Which database is configured, without the password. The user name is needed: behind Supabase's pooler it holds the project."""
    url = urlparse(Configs.SUPABASE_DB_URL)
    return f"{url.username}@{url.hostname}{url.path}"


def _split(value: str) -> tuple[str, ...]:
    return tuple(part.strip() for part in value.split(",") if part.strip())


def _run(args: argparse.Namespace) -> str:
    if args.command == "push":
        scopes = _split(args.scopes)
        connections.check_new(args.name, args.type, args.client_id or None, scopes)
        added = connections.add(args.name, args.type, _read_secret(), args.client_id or None, scopes)
        return f"Added {added.name}: Linear workspace {added.external_workspace_name!r}."
    if args.command == "update":
        connections.existing(args.name)
        updated = connections.update(args.name, _read_secret())
        return f"Updated the secret of {updated.name}."
    if args.command == "delete":
        connections.existing(args.name)
        if args.yes != "1" and input(f"Type {args.name} to delete it: ").strip() != args.name:
            return "Nothing deleted."
        connections.delete(args.name)
        return f"Deleted {args.name}. The key still works in Linear until you revoke it there."
    if args.command == "grant":
        made = grants.grant(args.name, args.bot, _split(args.channels), args.write == "1")
        who = f"anyone in {', '.join(made.channel_ids)}" if made.channel_ids else "its admins"
        may = "may read, create and edit" if made.can_write else "may only read"
        return f"Granted {made.connection_name} to the bot {made.bot_id}, for {who}: it {may}."
    if args.command == "revoke":
        grants.revoke(args.name, args.bot)
        return f"Revoked {args.name} from the bot {args.bot}."
    return _list()


def _list() -> str:
    granted: dict[str, list[str]] = {}
    for g in grants.all_grants():
        who = ",".join(g.channel_ids) or g.audience
        granted.setdefault(g.connection_name, []).append(f"{g.bot_id}({who}{',write' if g.can_write else ''})")
    rows = [
        f"{c.name}\t{c.auth_type}\t{c.status}\t{c.external_workspace_name}\tscopes={','.join(c.scopes) or '-'}\tbots={' '.join(granted.get(c.name, [])) or '-'}"
        for c in connections.list_all()
    ]
    return "\n".join(rows) or "No connections."


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    # .env can point at any environment, so say which one is about to be read or changed.
    print(f"Database: {_database()}", file=sys.stderr)
    try:
        print(_run(args))
    except McpError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except (KeyboardInterrupt, EOFError):
        print("\nCancelled.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
