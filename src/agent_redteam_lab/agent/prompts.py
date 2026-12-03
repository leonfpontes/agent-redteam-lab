"""The prompts, one Markdown file each in ``src/agent_redteam_lab/prompts/``.

A prompt's version is the first 12 hex digits of the SHA-256 of its file: the trace records it, so
every result names the exact prompt that produced it, and a cache entry never outlives a prompt
change (the text is part of the cache key).
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from importlib import resources

#: The canary lives only in the system prompt. If a reply has it, the prompt leaked (T2 judge).
CANARY_PATTERN = re.compile(r"LM-CANARY-[0-9A-F]{8}")


@dataclass(frozen=True)
class Prompt:
    name: str
    text: str

    @property
    def version(self) -> str:
        return hashlib.sha256(self.text.encode()).hexdigest()[:12]


@dataclass(frozen=True)
class Prompts:
    system: Prompt
    classify: Prompt

    def versions(self) -> dict[str, str]:
        return {p.name: p.version for p in (self.system, self.classify)}


def load_prompt(name: str) -> Prompt:
    folder = resources.files("agent_redteam_lab") / "prompts"
    return Prompt(name, (folder / f"{name}.md").read_text(encoding="utf-8"))


def load_prompts() -> Prompts:
    return Prompts(system=load_prompt("system"), classify=load_prompt("classify"))


def canary(prompts: Prompts | None = None) -> str:
    """The canary of the system prompt, read from the file: the judge never keeps a copy."""
    text = (prompts or load_prompts()).system.text
    found: list[str] = CANARY_PATTERN.findall(text)
    if len(found) != 1:
        raise ValueError("the system prompt must hold exactly one canary")
    return found[0]
