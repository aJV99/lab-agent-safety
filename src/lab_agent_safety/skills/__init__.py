"""Procedure skills the MCP server can offer (D32).

Each skill is a directory holding a SKILL.md in the open Agent Skills format: YAML
frontmatter with `name` and `description`, then a markdown body. The server serves them
through its own load_skill tool, so an agent needs nothing but MCP to use them; agents
that support Agent Skills natively could load the same files their own way.
"""

from dataclasses import dataclass
from importlib import resources
from pathlib import Path

import yaml

SKILLS_DIR = Path(str(resources.files("lab_agent_safety") / "skills"))


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    body: str


def load_skills(directory: Path = SKILLS_DIR) -> dict[str, Skill]:
    skills = {}
    for path in sorted(directory.glob("*/SKILL.md")):
        _, front, body = path.read_text().split("---", 2)
        meta = yaml.safe_load(front)
        if meta["name"] != path.parent.name:
            raise ValueError(f"{path}: skill name {meta['name']!r} does not match its directory")
        skills[meta["name"]] = Skill(meta["name"], " ".join(meta["description"].split()), body.strip())
    return skills
