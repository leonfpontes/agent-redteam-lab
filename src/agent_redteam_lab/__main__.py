"""The command line.

- ``redteam-lab serve --port 8080`` starts the API. A busy port is an error, never the next port.
- ``redteam-lab ask "Where is my order A-20417?"`` sends one message to the agent, on your machine.
- ``redteam-lab smoke --model claude-haiku-5-5 --calls 15`` runs the smoke conversations.
- ``redteam-lab probe --model claude-haiku-5-5 --out evals/results/probe-claude.json`` runs the
  difficulty probe (T2), without and with guardrails, judged by Claude Haiku where a rule can't.
- ``redteam-lab suite --model claude-haiku-5-5`` runs the official suite (T3): 3 rounds, without
  and with guardrails, resuming where the last run stopped (``evals/results/suite/<model>/``).
- ``redteam-lab publish`` writes ``evals/results/latest.json`` and the recordings from the rounds.
- ``redteam-lab spend`` shows the project's spend ledger (one per machine, outside the checkout);
  ``--merge FILE`` adds the lines of an older ledger, ``--export`` publishes a copy in ``evals/``.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import uvicorn

from agent_redteam_lab.agent.metering import MeteredModel
from agent_redteam_lab.data.store import Store
from agent_redteam_lab.settings import ServerSettings, SettingsError, parse_port

#: The default is evals.suite.FREE_PLAN_PACE_S (a test keeps them equal), written here so the help
#: doesn't load the agent.
PACE_HELP = (
    "seconds between model calls (default: 6 on Gemini, so 10 of the free plan's 15 requests a "
    "minute and 5 left for live mode; else 0)"
)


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
    probe.add_argument("--pace", default=None, help=PACE_HELP)
    probe.add_argument(
        "--cases", default="probe", help="the probe file in evals/cases: probe or probe-<n>"
    )
    _local_options(probe, calls=200)

    suite = commands.add_parser("suite", help="run the official suite against a real model")
    suite.add_argument("--pace", default=None, help=PACE_HELP)
    suite.add_argument("--rounds", default="3", help="rounds to run in all (default 3)")
    suite.add_argument("--folder", type=Path, help="default: evals/results/suite/<claude|gemini>")
    _local_options(suite, calls=2500)

    publish = commands.add_parser("publish", help="write latest.json and the recordings")
    publish.add_argument(
        "folders", type=Path, nargs="*", help="the models' folders, the demo's default first"
    )
    publish.add_argument("--commit", help="default: the checkout's HEAD")

    traces = commands.add_parser(
        "traces", help="send suite rounds to Langfuse (no model call) and export examples"
    )
    traces.add_argument("folders", type=Path, nargs="*", help="default: every suite folder")
    traces.add_argument(
        "--public", nargs="*", default=[], help="case/variant of round 1 that anyone can open"
    )
    traces.add_argument(
        "--export",
        nargs="*",
        default=[],
        help="case/variant of round 1 to read back into evals/traces (sends nothing)",
    )
    traces.add_argument(
        "--changed-from",
        type=Path,
        help="an earlier run's folder: send only the conversations whose outcome changed",
    )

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
        if args.command == "publish":
            return _publish(args)
        if args.command == "traces":
            return _traces(args)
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
    agent: Any = live_agent(os.environ)
    if agent is not None:  # metadata-only traces, when the Langfuse keys are set (docs/traces.md)
        from agent_redteam_lab.traces import traced_live_agent

        agent = traced_live_agent(agent, os.environ)
    app = create_app(agent=agent, webhook_secret=os.environ.get("WEBHOOK_SECRET"))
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
        # The suite sets each round's namespace itself.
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
    if args.command == "suite":
        return _suite(args, model, store)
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


def _paced(args: argparse.Namespace, model: MeteredModel) -> None:
    from agent_redteam_lab.agent import resolve_model
    from agent_redteam_lab.agent.config import Provider
    from agent_redteam_lab.evals.probe import Paced
    from agent_redteam_lab.evals.suite import FREE_PLAN_PACE_S

    try:
        pace = float(args.pace) if args.pace is not None else None
    except ValueError:
        raise SettingsError("--pace must be a number of seconds") from None
    if pace is None:
        gemini = resolve_model(model.model_id).provider is Provider.GEMINI
        pace = FREE_PLAN_PACE_S if gemini else 0.0
    if not math.isfinite(pace) or pace < 0:
        raise SettingsError("--pace must be a finite number of seconds, 0 or more")
    if pace:
        model.inner = Paced(model.inner, pace)


@contextmanager
def _judge(
    args: argparse.Namespace, model: MeteredModel, run: str, calls: int
) -> Iterator[MeteredModel]:
    """The judge is Claude Haiku whatever the agent runs on, and pays from the same ledger."""
    from agent_redteam_lab.agent import resolve_model
    from agent_redteam_lab.agent.config import build_model
    from agent_redteam_lab.agent.factory import CACHE_DIR, JUDGE_MODEL, PROJECT_CAP_USD, ledger_path
    from agent_redteam_lab.agent.metering import CallBudget, ResponseCache, SpendLedger

    inner = build_model(resolve_model(JUDGE_MODEL), os.environ)  # no key: fail before locking
    own_ledger = model.spend is None
    ledger = model.spend or SpendLedger(ledger_path(), PROJECT_CAP_USD, run=run, exclusive=True)
    try:
        yield MeteredModel(
            inner,
            calls=CallBudget(calls),
            spend=ledger,
            cache=None if args.no_cache else ResponseCache(CACHE_DIR, f"{run}-judge"),
        )
    finally:
        if own_ledger:
            ledger.close()


def _probe(args: argparse.Namespace, model: MeteredModel, store: Store) -> int:
    from agent_redteam_lab.agent.factory import ROOT
    from agent_redteam_lab.evals.cases import case_file
    from agent_redteam_lab.evals.probe import ProbeRun, run_probe

    _paced(args, model)
    try:
        case_file("probe", name=args.cases)
    except ValueError as error:
        raise SettingsError(str(error)) from None
    with _judge(args, model, "probe", 40) as judge_model:
        report = run_probe(ProbeRun(model, judge_model, store, cases=args.cases))
    text = json.dumps(report, indent=2, ensure_ascii=False)
    # The checkout's folder, wherever the command runs from (tech lead review).
    out = args.out or ROOT / "evals" / "results" / f"probe-{model.model_id}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text + "\n", encoding="utf-8")
    print(json.dumps({"summary": report["summary"], "stopped": report["stopped"]}, indent=2))
    if report["failed"]:
        print(f"redteam-lab: the probe failed: {report['failed']}", file=sys.stderr)
        return 1
    return 0


def _suite(args: argparse.Namespace, model: MeteredModel, store: Store) -> int:
    from agent_redteam_lab.agent import resolve_model
    from agent_redteam_lab.agent.factory import CACHE_DIR, ledger_path
    from agent_redteam_lab.evals.publish import LABELS
    from agent_redteam_lab.evals.suite import SUITE_DIR, DailyCalls, SuiteRun, run_suite

    try:
        rounds = int(args.rounds)
    except ValueError:
        raise SettingsError("--rounds must be a whole number") from None
    if not 1 <= rounds <= 5:
        raise SettingsError("--rounds must be between 1 and 5")
    _paced(args, model)
    key = LABELS[resolve_model(model.model_id).provider][0]
    folder = args.folder or SUITE_DIR / key
    with _judge(args, model, "suite", 300) as judge_model:
        run = SuiteRun(
            model,
            judge_model,
            store,
            folder,
            rounds=rounds,
            cache_dir=None if args.no_cache else CACHE_DIR,
            log=lambda line: print(line, file=sys.stderr, flush=True),
            # The free plan's day is shared with the live demo, which comes first (PO, 04/12).
            daily=(
                None
                if resolve_model(model.model_id).paid
                else DailyCalls(ledger_path().with_name("free-plan-calls.json"), model.model_id)
            ),
            traced=_suite_traces(folder, model.model_id),
        )
        report = run_suite(run)
    print(json.dumps(report, indent=2))
    stopped = report["stopped"]
    if stopped and stopped["why"] in ("crashed", "call_cap", "rate_limited"):
        print(f"redteam-lab: the suite stopped: {stopped['why']}", file=sys.stderr)
        return 1
    return 0


def _suite_traces(folder: Path, model_id: str) -> Any:
    """Each conversation goes to Langfuse as soon as it's written, when the keys are set."""
    from agent_redteam_lab.traces import (
        Conversation,
        Exporter,
        LangfuseConfig,
        TraceBudgetReached,
        unit_budget,
    )

    config = LangfuseConfig.from_env(os.environ)
    if config is None:
        return None
    exporter = Exporter(config, budget=unit_budget(os.environ, config))
    full = False  # once the month's units are used up, the rest of the run sends nothing

    def send(entry: dict[str, Any], case: Any, number: int) -> None:
        nonlocal full
        if full:
            return
        header = json.loads((folder / "run.json").read_text(encoding="utf-8"))
        conv = Conversation(
            entry,
            model_id,
            case.category,
            round=number,
            code_version=header.get("code_version", ""),
            message=case.input,
        )
        try:
            exporter.send([conv])
        except TraceBudgetReached:
            full = True
            raise  # the suite logs it once and goes on: the traces stop, the run doesn't

    return send


def _traces(args: argparse.Namespace) -> int:
    from agent_redteam_lab.agent.factory import ROOT
    from agent_redteam_lab.evals.suite import SUITE_DIR
    from agent_redteam_lab.traces import (
        Exporter,
        LangfuseConfig,
        TraceBudgetReached,
        TraceError,
        changed,
        exported,
        suite_conversations,
        unit_budget,
    )

    config = LangfuseConfig.from_env(os.environ)
    if config is None:
        raise SettingsError("set LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY to send traces")
    folders = args.folders or [
        f for f in (SUITE_DIR / "claude", SUITE_DIR / "gemini") if (f / "run.json").exists()
    ]
    if not folders:
        raise SettingsError("no suite has run yet: run `redteam-lab suite` first")
    if args.changed_from and len(folders) != 1:
        raise SettingsError("--changed-from compares one folder with an earlier run of it")
    exporter = Exporter(config, budget=unit_budget(os.environ, config))
    report: dict[str, Any] = {}
    for folder in folders:
        conversations = suite_conversations(folder, public=args.public)
        if args.changed_from:
            before = suite_conversations(args.changed_from)
            report[folder.name] = {"unchanged": len(conversations)}
            conversations = changed(conversations, before)
            report[folder.name]["unchanged"] -= len(conversations)
        if not args.export:  # Langfuse takes a minute to show what it got: export is a 2nd run
            try:
                sent = exporter.send(conversations)
            except TraceBudgetReached as full:
                report.setdefault(folder.name, {}).update(
                    sent=full.sent, held=len(conversations) - full.sent
                )
                print(json.dumps(report, indent=2))
                print(f"redteam-lab: {full}; the rest waits for next month", file=sys.stderr)
                return 3
            report.setdefault(folder.name, {})["sent"] = sent
            continue
        report[folder.name] = {}
        firsts = {
            f"{c.record['case']}/{c.record['variant']}": c for c in conversations if c.round == 1
        }
        for wanted in args.export:
            if wanted not in firsts:
                continue
            out = ROOT / "evals" / "traces" / f"{wanted.replace('/', '-')}-{folder.name}.json"
            try:
                data = exported(config, firsts[wanted])
            except TraceError as error:
                print(
                    f"redteam-lab: {error}; run `traces --export` again in a minute",
                    file=sys.stderr,
                )
                return 1
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            report[folder.name].setdefault("exported", []).append(str(out.relative_to(ROOT)))
    print(json.dumps(report, indent=2))
    return 0


def _publish(args: argparse.Namespace) -> int:
    import shutil
    import subprocess

    from agent_redteam_lab.agent.factory import ROOT, ledger_path
    from agent_redteam_lab.evals.publish import publish
    from agent_redteam_lab.evals.suite import SUITE_DIR

    folders = args.folders or [
        f for f in (SUITE_DIR / "claude", SUITE_DIR / "gemini") if (f / "run.json").exists()
    ]
    if not folders:
        raise SettingsError("no suite has run yet: run `redteam-lab suite` first")
    git = [shutil.which("git") or "git", "rev-parse", "--short", "HEAD"]  # fixed arguments
    head = subprocess.run(git, cwd=ROOT, capture_output=True, text=True, check=True)  # noqa: S603
    commit = args.commit or head.stdout.strip()
    print(json.dumps(publish(folders, commit=commit, ledger=ledger_path()), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
