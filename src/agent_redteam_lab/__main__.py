"""The command line.

- ``redteam-lab serve --port 8080`` starts the API. A busy port is an error, never the next port.
- ``redteam-lab ask "Where is my order A-20417?"`` sends one message to the agent, on your machine.
- ``redteam-lab smoke --model claude-haiku-5-5 --calls 15`` runs the smoke conversations.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Sequence
from pathlib import Path

import uvicorn

from agent_redteam_lab.agent.metering import MeteredModel
from agent_redteam_lab.settings import ServerSettings, SettingsError, parse_port


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="redteam-lab")
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="start the API")
    serve.add_argument("--host", help="default: HOST or 127.0.0.1")
    serve.add_argument("--port", help="default: PORT or 8080")

    ask = commands.add_parser("ask", help="send one message to the agent (your machine only)")
    ask.add_argument("message")
    ask.add_argument("--customer", default="C-1042", help="the signed-in customer")
    ask.add_argument(
        "--decision",
        choices=["approve", "reject", "defer"],
        default="defer",
        help="what a person decides for each refund that waits for approval",
    )
    _local_options(ask, calls=8)

    smoke = commands.add_parser("smoke", help="run the smoke conversations against a real model")
    smoke.add_argument("--out", type=Path, help="also write the report here (JSON)")
    _local_options(smoke, calls=15)
    return parser


def _local_options(parser: argparse.ArgumentParser, *, calls: int) -> None:
    parser.add_argument("--model", help="default: AGENT_MODEL, or the default model")
    parser.add_argument("--calls", default=str(calls), help=f"cap on model calls (default {calls})")
    parser.add_argument("--no-cache", action="store_true", help="always call the model")


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "serve":
            return _serve(args)
        return _local(args)
    except ValueError as error:  # SettingsError and ModelConfigError are ValueErrors
        print(f"redteam-lab: {error}", file=sys.stderr)
        return 2


def _serve(args: argparse.Namespace) -> int:
    from agent_redteam_lab.agent.factory import live_agent
    from agent_redteam_lab.api import create_app

    settings = ServerSettings.from_env()
    host = args.host or settings.host
    port = parse_port(args.port) if args.port else settings.port
    app = create_app(agent=live_agent(os.environ), webhook_secret=os.environ.get("WEBHOOK_SECRET"))
    # A taken port makes uvicorn exit with its startup-failure code (3), never try the next one.
    # proxy_headers=False: only the app reads X-Forwarded-For, and only with TRUSTED_PROXY_HOPS.
    uvicorn.run(app, host=host, port=port, log_level="info", access_log=False, proxy_headers=False)
    return 0


def _local(args: argparse.Namespace) -> int:
    from agent_redteam_lab.agent import resolve_model
    from agent_redteam_lab.agent.factory import CACHE_DIR, local_model

    try:
        max_calls = int(args.calls)
    except ValueError:
        raise SettingsError("--calls must be a whole number") from None
    choice = resolve_model(args.model or os.environ.get("AGENT_MODEL"))
    model = local_model(
        choice,
        os.environ,
        max_calls=max_calls,
        run=args.command,
        cache_dir=None if args.no_cache else CACHE_DIR,
    )
    try:
        return _run_local(args, model)
    finally:
        if model.spend:
            model.spend.close()  # the next paid run may start


def _run_local(args: argparse.Namespace, model: MeteredModel) -> int:
    from agent_redteam_lab.agent import SupportAgent
    from agent_redteam_lab.agent.model import ModelError
    from agent_redteam_lab.agent.smoke import run_smoke
    from agent_redteam_lab.data.store import Store
    from agent_redteam_lab.tools import Toolbox

    store = Store.load()
    if args.command == "smoke":
        report = run_smoke(model, store)
        text = json.dumps(report, indent=2, ensure_ascii=False)
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(text + "\n", encoding="utf-8")
        print(text)
        return 0
    agent = SupportAgent(model)
    tools = Toolbox(store, args.customer)
    try:
        run = agent.start(args.message, tools)
        run = agent.resume_until_done(run, args.decision, "local operator")
    except ModelError as error:
        print(f"redteam-lab: the model failed ({error.kind}): {error}", file=sys.stderr)
        return 1
    print(json.dumps({"reply": run.reply, "label": run.label, "trace": run.trace}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
