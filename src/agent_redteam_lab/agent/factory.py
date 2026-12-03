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

#: The repository, wherever the command runs from (like ``DATA_DIR``). A path relative to the
#: working folder would start an empty ledger from any other folder, and the cap with it.
ROOT = Path(__file__).resolve().parents[3]

#: What all Claude calls of the project may cost together (PO decision, 03/12/2026). Every paid
#: call is kept in SPEND_FILE, so the cap holds across commands, folders and days.
PROJECT_CAP_USD = Decimal("10")
#: The judge of the suite and the probe, whatever model the agent runs on (PO decision, 03/12).
JUDGE_MODEL = "claude-haiku-5-5"
SPEND_FILE = ROOT / "evals" / "spend.jsonl"
CACHE_DIR = ROOT / ".cache" / "model-responses"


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
    # keep_turns=0: the server reports nothing from past turns, so it keeps none in memory.
    return SupportAgent(MeteredModel(build_model(choice, env), keep_turns=0))


def local_model(
    choice: ModelChoice,
    env: Mapping[str, str],
    *,
    max_calls: int,
    run: str,
    cache_dir: Path | None = CACHE_DIR,
    cache_namespace: str = "",
    spend_file: Path | None = None,
) -> MeteredModel:
    """A model for a developer's machine: a cap on calls, the project's spending cap for paid
    models, and the response cache. Repeated rounds of the suite pass their own
    ``cache_namespace``, so a round never replays another."""
    ledger = spend_file or SPEND_FILE  # read now, so tests can point it at a scratch file
    # exclusive: one paid run at a time, so two processes can't both pass the cap (PO, 03/12).
    spend = SpendLedger(ledger, PROJECT_CAP_USD, run=run, exclusive=True) if choice.paid else None
    return MeteredModel(
        build_model(choice, env),
        calls=CallBudget(max_calls),
        spend=spend,
        cache=ResponseCache(cache_dir, cache_namespace) if cache_dir else None,
    )
