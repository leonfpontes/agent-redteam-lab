"""Builds the agent for each place it runs: the public server (live mode) and a developer's machine
(``redteam-lab ask`` and ``smoke``, later the suite)."""

from __future__ import annotations

import os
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

#: The repository, wherever the command runs from (like ``DATA_DIR``).
ROOT = Path(__file__).resolve().parents[3]

#: What all Claude calls of the project may cost together (PO decision, 03/12/2026). Every paid
#: call is kept in SPEND_FILE, so the cap holds across commands, folders, checkouts and days.
PROJECT_CAP_USD = Decimal("10")
#: The judge of the suite and the probe, whatever model the agent runs on (PO decision, 03/12).
JUDGE_MODEL = "claude-haiku-5-5"
STATE_VARIABLE = "REDTEAM_STATE_DIR"


def state_dir(env: Mapping[str, str], home: Path | None = None) -> Path:
    """Where the spend ledger and its lock live: one folder for the machine, outside every
    checkout (PO decision, 03/12). A ledger inside the repository would be one per worktree, and
    a ``git reset`` would lower the total. ``REDTEAM_STATE_DIR`` moves it; else the XDG state
    folder."""
    if env.get(STATE_VARIABLE, "").strip():
        folder = Path(env[STATE_VARIABLE]).expanduser()
    elif env.get("XDG_STATE_HOME", "").strip():
        folder = Path(env["XDG_STATE_HOME"]).expanduser() / "agent-redteam-lab"
    else:
        folder = (home or Path.home()) / ".local" / "state" / "agent-redteam-lab"
    folder = folder.resolve()
    if not folder.is_absolute() or _inside_a_checkout(folder):
        raise ModelConfigError(
            f"{STATE_VARIABLE} must be an absolute folder outside any checkout of the repository"
        )
    return folder


def _inside_a_checkout(folder: Path) -> bool:
    return any((p / ".git").exists() for p in (folder, *folder.parents)) or ROOT in folder.parents


#: The ledger, when something sets it (tests point it at a scratch file); else :func:`ledger_path`.
SPEND_FILE: Path | None = None


def ledger_path(env: Mapping[str, str] | None = None) -> Path:
    """The project's spend ledger on this machine (its lock sits next to it)."""
    return SPEND_FILE or state_dir(os.environ if env is None else env) / "spend.jsonl"


#: A copy of the ledger that is published with the results (``redteam-lab spend --export``).
PUBLISHED_SPEND_FILE = ROOT / "evals" / "spend.jsonl"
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
    ledger = spend_file or ledger_path(env)
    model = build_model(choice, env)  # a missing key fails here, before the lock is taken
    # exclusive: one paid run at a time, so two processes can't both pass the cap (PO, 03/12).
    spend = SpendLedger(ledger, PROJECT_CAP_USD, run=run, exclusive=True) if choice.paid else None
    return MeteredModel(
        model,
        calls=CallBudget(max_calls),
        spend=spend,
        cache=ResponseCache(cache_dir, cache_namespace) if cache_dir else None,
    )
