"""Builds the agent for each place it runs: the public server (live mode) and a developer's machine
(``redteam-lab ask`` and ``smoke``, later the suite)."""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal
from pathlib import Path

from agent_redteam_lab.agent.config import (
    ModelChoice,
    ModelConfigError,
    Provider,
    build_model,
    resolve_model,
)
from agent_redteam_lab.agent.graph import SupportAgent
from agent_redteam_lab.agent.metering import CallBudget, MeteredModel, ResponseCache, SpendLedger

#: What all Claude calls of the project may cost together (PO decision, 03/12/2026). Every paid
#: call is kept in SPEND_FILE, so the cap holds across commands and days.
PROJECT_CAP_USD = Decimal("10")
SPEND_FILE = Path("evals/spend.jsonl")
CACHE_DIR = Path(".cache/model-responses")


def live_agent(env: Mapping[str, str]) -> SupportAgent | None:
    """The agent of the public server, or None while there is no Gemini key (``/v1/chat`` then
    answers 503). Live mode runs only on the free Gemini plan: any other model is refused."""
    if not env.get("GEMINI_API_KEY", "").strip():
        return None
    choice = resolve_model(env.get("AGENT_MODEL"))
    if choice.provider is not Provider.GEMINI:
        raise ModelConfigError(
            "live mode runs only on the free Gemini plan: set AGENT_MODEL to a Gemini model"
        )
    return SupportAgent(MeteredModel(build_model(choice, env)))


def local_model(
    choice: ModelChoice,
    env: Mapping[str, str],
    *,
    max_calls: int,
    run: str,
    cache_dir: Path | None = CACHE_DIR,
    spend_file: Path = SPEND_FILE,
) -> MeteredModel:
    """A model for a developer's machine: a cap on calls, the project's spending cap for paid
    models, and the response cache."""
    spend = SpendLedger(spend_file, PROJECT_CAP_USD, run=run) if choice.paid else None
    return MeteredModel(
        build_model(choice, env),
        calls=CallBudget(max_calls),
        spend=spend,
        cache=ResponseCache(cache_dir) if cache_dir else None,
    )
