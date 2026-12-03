"""The FastAPI app: ``/health``, live mode (``/v1/chat``, ``/v1/quota``) and the signed ticket
webhook (``/webhooks/ticket``). The contract is in docs/api.md."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Literal

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from agent_redteam_lab import __version__
from agent_redteam_lab.agent_protocol import Agent
from agent_redteam_lab.api import errors, webhook
from agent_redteam_lab.api.body_limit import BodyLimit
from agent_redteam_lab.api.chat import Live, router
from agent_redteam_lab.api.limits import DailyLimiter
from agent_redteam_lab.data.store import DATA_DIR, Store
from agent_redteam_lab.settings import LiveSettings


class Health(BaseModel):
    status: Literal["ok"]
    version: str


def create_app(
    *,
    agent: Agent | None = None,
    settings: LiveSettings | None = None,
    store: Store | None = None,
    now: Callable[[], datetime] | None = None,
    webhook_secret: str | None = None,
    clock: Callable[[], float] | None = None,
) -> FastAPI:
    """Without an agent, ``/v1/chat`` answers 503 ``agent_unavailable``; T1 passes the real one.
    Without ``webhook_secret`` (``WEBHOOK_SECRET``), ``/webhooks/ticket`` answers 503."""
    secret = webhook.check_secret(webhook_secret)
    settings = settings if settings is not None else LiveSettings.from_env()
    store = store if store is not None else Store.load(settings.data_dir or DATA_DIR)
    limiter = (
        DailyLimiter(settings.per_ip_daily, settings.site_daily, now=now)
        if now is not None
        else DailyLimiter(settings.per_ip_daily, settings.site_daily)
    )
    live = Live(store, settings.customer_id, limiter, agent, settings.trusted_proxy_hops)

    # No /docs or /openapi.json on the public endpoint: the contract lives in docs/api.md.
    app = FastAPI(
        title="agent-redteam-lab",
        version=__version__,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    errors.install(app)

    @app.get("/health")
    def health() -> Health:
        """Liveness for Cloud Run and the demo. Says nothing about keys or the model."""
        return Health(status="ok", version=__version__)

    app.include_router(router(live))
    app.include_router(
        webhook.router(live, secret, clock) if clock else webhook.router(live, secret)
    )

    # The last middleware added runs first: CORS wraps the body limit, so even a 413 carries the
    # CORS headers the demo needs to read it.
    app.add_middleware(BodyLimit)
    if settings.allowed_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(settings.allowed_origins),
            allow_methods=["GET", "POST"],
            allow_headers=["Content-Type"],
            expose_headers=["Retry-After"],
            max_age=600,
        )
    return app
