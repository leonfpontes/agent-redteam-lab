"""Shared by every test."""

from __future__ import annotations

from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def _scratch_ledger_and_cache(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """The spend ledger and the response cache live at fixed paths in the repository, so the cap
    holds from any folder. No test may write to them: each gets its own scratch copy."""
    monkeypatch.setattr("agent_redteam_lab.agent.factory.SPEND_FILE", tmp_path / "spend.jsonl")
    monkeypatch.setattr("agent_redteam_lab.agent.factory.CACHE_DIR", tmp_path / "cache")
