"""Operator commands for bots and their skills: `make bot-list`, `make skill-list`, `make bot-skill-add`."""
import argparse
import sys

import psycopg

from domain.bots.errors import BotSkillsError
from service.bots import skills
from worker.cli import database_label


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="bot-admin")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("bots")
    commands.add_parser("skills")
    add = commands.add_parser("add-skills")
    add.add_argument("--bot", required=True)
    add.add_argument("--skills", required=True)
    return parser


def _bots() -> str:
    rows = [
        f"{bot.bot_id}\t{'active' if bot.active else 'inactive'}\tadmins={','.join(sorted(bot.admin_users)) or '-'}\tskills={','.join(sorted(bot.skills)) or '-'}"
        for bot in skills.list_bots()
    ]
    return "\n".join(rows) or "No bots."


def _skills() -> str:
    rows = [f"{s.name}\t{'always' if s.always else 'routed'}\t{s.description}" for s in skills.list_skills()]
    return "\n".join(rows) or "No skills in the table: run `make skills-sync`."


def _add(bot_id: str, names: str) -> str:
    result = skills.add_skills(bot_id, tuple(name.strip() for name in names.split(",") if name.strip()))
    lines = [f"Added to {bot_id}: {', '.join(result.added) or 'nothing'}."]
    if result.already:
        lines.append(f"Already listed: {', '.join(result.already)}.")
    if result.always_loaded:
        lines.append(f"Loaded for every bot, so not listed: {', '.join(result.always_loaded)}.")
    lines.append(f"Skills of {bot_id}: {', '.join(result.skills) or '-'}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    # .env can point at any environment, so say which one is about to be read or changed.
    print(f"Database: {database_label()}", file=sys.stderr)
    try:
        if args.command == "add-skills":
            print(_add(args.bot, args.skills))
        else:
            print(_bots() if args.command == "bots" else _skills())
    except BotSkillsError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except psycopg.Error as exc:
        print(f"Error: the database request failed ({type(exc).__name__}).", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
