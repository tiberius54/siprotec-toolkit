"""The workflow skills shipped with the toolkit (Agent Skills format: a folder with SKILL.md).

The same files serve every AI: the MCP server offers them as prompts, and
`siprotec setup-ai` copies them where a client looks for skills.
"""

from __future__ import annotations

from dataclasses import dataclass
from importlib import resources
from pathlib import Path


@dataclass
class Skill:
    name: str
    description: str
    body: str  # without the front matter
    folder: Path


def skills_root() -> Path:
    return Path(str(resources.files("siprotec_toolkit.agent") / "skills"))


def _front_matter(text: str) -> tuple[dict[str, str], str]:
    if not text.startswith("---"):
        return {}, text
    head, _, body = text[3:].partition("\n---")
    meta = {}
    for line in head.strip().splitlines():
        k, _, v = line.partition(":")
        meta[k.strip()] = v.strip()
    return meta, body.lstrip("\n")


def load() -> list[Skill]:
    out = []
    for f in sorted(skills_root().glob("*/SKILL.md")):
        meta, body = _front_matter(f.read_text(encoding="utf-8"))
        out.append(Skill(meta.get("name", f.parent.name), meta.get("description", ""), body, f.parent))
    return out
