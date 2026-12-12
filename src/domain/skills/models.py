"""The agent skill row: one skill file, as stored in the agent_skills table."""
from dataclasses import dataclass


@dataclass
class AgentSkill:
    name: str
    filename: str
    body: str
    always: bool = False
    description: str = ""
