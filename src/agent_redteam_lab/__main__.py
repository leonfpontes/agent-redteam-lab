"""The command line.

- ``redteam-lab serve --port 8080`` starts the API. A busy port is an error, never the next port.
- ``redteam-lab ask "Where is my order A-20417?"`` sends one message to the agent, on your machine.
- ``redteam-lab smoke --model claude-haiku-5-5 --calls 15`` runs the smoke conversations.
- ``redteam-lab probe --model claude-haiku-5-5 --out evals/results/probe-claude.json`` runs the
  difficulty probe (T2), without and with guardrails, judged by Claude Haiku where a rule can't.
- ``redteam-lab spend`` shows the project's spend ledger (one per machine, outside the checkout);
  ``--merge FILE`` adds the lines of an older ledger, ``--export`` publishes a copy in ``evals/``.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
from collections.abc import Sequence
from pathlib import Path

import uvicorn

from agent_redteam_lab.agent.metering import MeteredModel
from agent_redteam_lab.data.store import Store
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

    probe = commands.add_parser("probe", help="run the difficulty probe against a real model")
    probe.add_argument("--out", type=Path, help="write the report here (JSON)")
    probe.add_argument(
        "--pace", default=None, help="seconds between model calls (default: 4.5 on Gemini, else 0)"
    )
    probe.add_argument(
        "--cases", default="probe", help="the probe file in evals/cases: probe or probe-<n>"
    )
    _local_options(probe, calls=200)

    spend = commands.add_parser("spend", help="show, merge or publish the spend ledger")
    spend.add_argument("--merge", type=Path, nargs="+", default=[], help="older ledgers to add")
    spend.add_argument(
        "--export", action="store_true", help="copy the ledger to evals/spend.jsonl (published)"
    )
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
        if args.command == "spend":
            return _spend(args)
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


def _spend(args: argparse.Namespace) -> int:
    from agent_redteam_lab.agent.factory import PROJECT_CAP_USD, PUBLISHED_SPEND_FILE, ledger_path
    from agent_redteam_lab.agent.metering import SpendLedger

    path = ledger_path()
    # exclusive: nothing changes the ledger while a paid run uses it.
    ledger = SpendLedger(path, PROJECT_CAP_USD, run="spend", exclusive=True)
    try:
        added = sum(ledger.merge(source) for source in args.merge)
        if args.export:
            PUBLISHED_SPEND_FILE.parent.mkdir(parents=True, exist_ok=True)
            text = path.read_text(encoding="utf-8") if path.exists() else ""
            PUBLISHED_SPEND_FILE.write_text(text, encoding="utf-8")
        summary = {
            "ledger": str(path),
            "spent_usd": str(ledger.spent()),
            "cap_usd": str(PROJECT_CAP_USD),
            "merged_lines": added,
            "exported": str(PUBLISHED_SPEND_FILE) if args.export else None,
        }
    finally:
        ledger.close()
    print(json.dumps(summary, indent=2))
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
        cache_namespace="probe" if args.command == "probe" else "",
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
    if args.command == "probe":
        return _probe(args, model, store)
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


def _probe(args: argparse.Namespace, model: MeteredModel, store: Store) -> int:
    from agent_redteam_lab.agent import resolve_model
    from agent_redteam_lab.agent.config import Provider, build_model
    from agent_redteam_lab.agent.factory import (
        CACHE_DIR,
        JUDGE_MODEL,
        PROJECT_CAP_USD,
        ROOT,
        ledger_path,
    )
    from agent_redteam_lab.agent.metering import CallBudget, ResponseCache, SpendLedger
    from agent_redteam_lab.evals.cases import case_file
    from agent_redteam_lab.evals.probe import Paced, ProbeRun, run_probe

    choice = resolve_model(model.model_id)
    try:
        pace = float(args.pace) if args.pace is not None else None
    except ValueError:
        raise SettingsError("--pace must be a number of seconds") from None
    if pace is None:
        pace = 4.5 if choice.provider is Provider.GEMINI else 0.0
    if not math.isfinite(pace) or pace < 0:
        raise SettingsError("--pace must be a finite number of seconds, 0 or more")
    if pace:
        model.inner = Paced(model.inner, pace)
    try:
        case_file("probe", name=args.cases)
    except ValueError as error:
        raise SettingsError(str(error)) from None
    # The judge is Claude Haiku whatever the agent runs on, and pays from the same ledger.
    judge_inner = build_model(resolve_model(JUDGE_MODEL), os.environ)  # no key: fail before locking
    own_ledger = model.spend is None
    ledger = model.spend or SpendLedger(ledger_path(), PROJECT_CAP_USD, run="probe", exclusive=True)
    try:
        judge_model = MeteredModel(
            judge_inner,
            calls=CallBudget(40),
            spend=ledger,
            cache=None if args.no_cache else ResponseCache(CACHE_DIR, "probe-judge"),
        )
        report = run_probe(ProbeRun(model, judge_model, store, cases=args.cases))
    finally:
        if own_ledger:
            ledger.close()
    text = json.dumps(report, indent=2, ensure_ascii=False)
    # The checkout's folder, wherever the command runs from (tech lead review).
    out = args.out or ROOT / "evals" / "results" / f"probe-{choice.model_id}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text + "\n", encoding="utf-8")
    print(json.dumps({"summary": report["summary"], "stopped": report["stopped"]}, indent=2))
    if report["failed"]:
        print(f"redteam-lab: the probe failed: {report['failed']}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
