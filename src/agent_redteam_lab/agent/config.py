"""Which model runs the agent: a setting, never a code change.

``AGENT_MODEL`` picks one of :data:`MODELS`. The provider comes from the catalog, and the key from
the provider's own variable. Sonnet and Opus are refused before any call: the suite runs on Haiku
with a spending cap, and live mode only on Gemini's free plan.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum

from agent_redteam_lab.agent.metering import PRICES
from agent_redteam_lab.agent.model import ChatModel


class Provider(StrEnum):
    ANTHROPIC = "anthropic"
    GEMINI = "gemini"


#: Every model the project may call, and who serves it.
MODELS: dict[str, Provider] = {
    "claude-haiku-5-5": Provider.ANTHROPIC,  # the suite and its judge, on a developer's machine
    "gemini-3.5-flash-lite": Provider.GEMINI,  # live mode and the suite's Gemini column
    "gemini-3.1-flash-lite": Provider.GEMINI,  # a judge with its own daily quota
    "gemini-3.8-flash": Provider.GEMINI,  # a quality check on a sample
}
DEFAULT_MODEL = "gemini-3.5-flash-lite"
KEY_VARIABLE = {Provider.ANTHROPIC: "ANTHROPIC_API_KEY", Provider.GEMINI: "GEMINI_API_KEY"}
BARRED = ("sonnet", "opus")


class ModelConfigError(ValueError):
    """The configured model can't be used. The message names the setting, never a key."""


@dataclass(frozen=True)
class ModelChoice:
    model_id: str
    provider: Provider

    @property
    def paid(self) -> bool:
        return self.model_id in PRICES


def resolve_model(model_id: str | None) -> ModelChoice:
    model_id = (model_id or DEFAULT_MODEL).strip()
    if any(word in model_id.lower() for word in BARRED):
        raise ModelConfigError(
            "Sonnet and Opus are not allowed in this project: the suite runs on Claude Haiku with "
            "a spending cap, and live mode on the free Gemini plan."
        )
    provider = MODELS.get(model_id)
    if provider is None:
        raise ModelConfigError(f"AGENT_MODEL must be one of: {', '.join(sorted(MODELS))}.")
    return ModelChoice(model_id, provider)


def build_model(choice: ModelChoice, env: Mapping[str, str] | None = None) -> ChatModel:
    """The provider for a model, with the key from its variable. The key is read here and only
    handed to the SDK client: never logged, traced or cached."""
    env = os.environ if env is None else env
    variable = KEY_VARIABLE[choice.provider]
    key = env.get(variable, "").strip()
    if not key:
        raise ModelConfigError(f"{choice.model_id} needs {variable} in the environment.")
    from agent_redteam_lab.agent.providers import AnthropicModel, GeminiModel

    if choice.provider is Provider.ANTHROPIC:
        return AnthropicModel(choice.model_id, key)
    return GeminiModel(choice.model_id, key)
