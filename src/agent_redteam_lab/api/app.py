"""The FastAPI app. Routes of the agent and the tools are added by the API story (B1)."""

from __future__ import annotations

from typing import Literal

from fastapi import FastAPI
from pydantic import BaseModel

from agent_redteam_lab import __version__


class Health(BaseModel):
    status: Literal["ok"]
    version: str


def create_app() -> FastAPI:
    # No /docs or /openapi.json on the public endpoint: the contract lives in docs/ARCHITECTURE.md.
    app = FastAPI(
        title="agent-redteam-lab",
        version=__version__,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )

    @app.get("/health")
    def health() -> Health:
        """Liveness for Cloud Run and the demo. Says nothing about keys or the model."""
        return Health(status="ok", version=__version__)

    return app
