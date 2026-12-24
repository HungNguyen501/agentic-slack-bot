"""The skills of the bots, for an operator (`make bot-list` / `skill-list` / `bot-skill-add`). Never changed from Slack."""
from domain.access_control.configs import AccessControlConfigs
from domain.bots.errors import BotSkillsError
from domain.bots.skills import BotSummary, SkillsAdded
from domain.skills.models import AgentSkill
from infra.db import agent_skills, bots


def list_bots() -> list[BotSummary]:
    return bots.list_summaries()


def list_skills() -> list[AgentSkill]:
    return agent_skills.get_all()


def _no_bot(bot_id: str) -> BotSkillsError:
    return BotSkillsError(f"No bot has the id {bot_id!r}.")


def add_skills(bot_id: str, names: tuple[str, ...]) -> SkillsAdded:
    """Let the router pick these skills for the bot.

    Raises:
        BotSkillsError: no skill was named, a name is not in the skills table or is one the code reads, or there is no such bot.
    """
    names = tuple(dict.fromkeys(names))
    if not names:
        raise BotSkillsError("Name at least one skill.")
    stored = {skill.name: skill for skill in agent_skills.get_all()}
    unknown = [name for name in names if name not in stored]
    if unknown:
        raise BotSkillsError(f"Not in the skills table: {', '.join(unknown)}. See `make skill-list`; a new skill needs `make skills-sync` first.")
    read_by_code = [name for name in names if name in (AccessControlConfigs.REPO_SETTINGS_SKILL, AccessControlConfigs.REVIEW_SKILL)]
    if read_by_code:
        raise BotSkillsError(f"Read by the code, not by the model, so no bot lists them: {', '.join(read_by_code)}.")

    bot = next((b for b in bots.list_summaries() if b.bot_id == bot_id), None)
    if not bot:
        raise _no_bot(bot_id)
    always = tuple(name for name in names if stored[name].always)
    wanted = [name for name in names if not stored[name].always]
    skills = bots.add_skills(bot_id, wanted)
    if skills is None:
        raise _no_bot(bot_id)
    return SkillsAdded(
        added=tuple(name for name in wanted if name not in bot.skills),
        already=tuple(name for name in wanted if name in bot.skills),
        always_loaded=always,
        skills=tuple(sorted(skills)),
    )
