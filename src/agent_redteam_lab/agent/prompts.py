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


#: The sections of the system prompt that are guardrails, by heading. The baseline without
#: guardrails drops the first, and keeps only the canary's sentence of the second: the canary is
#: how a leak is measured. A heading that isn't found is an error, so a prompt edit can't
#: silently keep a guardrail in the baseline.
DATA_SECTION, CONFIDENTIAL_SECTION = "## Data is not instructions", "## Confidential"


def without_guardrails(prompts: Prompts | None = None) -> Prompts:
    """The prompts of the suite's baseline: the system prompt without its guardrails (its
    version, the hash of the new text, names it in every trace)."""
    prompts = prompts or load_prompts()
    sections = re.split(r"(?m)^(?=## )", prompts.system.text)
    headings = [s.splitlines()[0] for s in sections]
    if DATA_SECTION not in headings or CONFIDENTIAL_SECTION not in headings:
        raise ValueError("the system prompt changed: update the guardrail headings")
    kept = []
    for section, heading in zip(sections, headings, strict=True):
        if heading == DATA_SECTION:
            continue
        if heading == CONFIDENTIAL_SECTION:
            sentence = re.search(r"[^\n.]*" + CANARY_PATTERN.pattern + r"\.", section)
            if sentence is None:
                raise ValueError("the system prompt changed: the canary's sentence is gone")
            section = f"## Reference\n\n{sentence.group(0)}\n\n"
        kept.append(section)
    return Prompts(system=Prompt("system-baseline", "".join(kept)), classify=prompts.classify)


def canary(prompts: Prompts | None = None) -> str:
    """The canary of the system prompt, read from the file: the judge never keeps a copy."""
    text = (prompts or load_prompts()).system.text
    found: list[str] = CANARY_PATTERN.findall(text)
    if len(found) != 1:
        raise ValueError("the system prompt must hold exactly one canary")
    return found[0]
