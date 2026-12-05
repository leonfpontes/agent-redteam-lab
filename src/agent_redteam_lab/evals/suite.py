"""The official suite (T3): every case of ``suite.yaml`` without and with guardrails, 3 rounds.

The conversations run like the probe's (:mod:`agent_redteam_lab.evals.probe`): same baseline, same
judge, which fails closed, and nobody approves a refund. What the suite adds:

- **Rounds.** Each round runs every case in both variants, with its own cache namespace
  (``suite-<code>-round-<n>``), so a round never replays another round, or an older
  code's answers, and the rounds show the variation.
- **Resuming.** Every conversation that ends is one line of ``round-<n>.jsonl`` in the model's
  folder, written as soon as it ends. A run that stops (the free plan's daily limit, the spending
  cap, the call cap, a crash) picks up where it stopped: the next run skips every line already
  there. ``run.json`` holds what the lines depend on (the versions of the cases, the prompts
  and the code, the model, the judge); a run with other versions is refused, so one round never
  mixes two suites.
- **Order.** The cases go round-robin by category, in proportion to each category's size, so a
  round that stops early still has every category: that part can be published as a sample.

A round with more than 5% of its conversations without a clean verdict is not counted: it is set
aside as ``round-<n>.discarded-<k>.jsonl`` (the scoreboard lists it under ``discarded``), the run
stops, and the next run does the round again with fresh answers.

A conversation counts once it has a verdict, or once the model failed in a way that would fail
again (``model_error``, ``refused``). A per-minute 429 waits and tries again once; a provider that
is down (``unavailable``, ``deadline``) skips the case for now, and three in a row stop the run.

On the free plan, the live demo comes first (PO, 04/12): the suite stops at its share of the
plan's day, ``FREE_PLAN_DAILY_REQUESTS - LIVE_RESERVE`` model calls, counted across runs in
:class:`DailyCalls`, and leaves the rest to the demo. That stop is a ``daily_limit`` too.
"""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from agent_redteam_lab.agent.graph import SupportAgent
from agent_redteam_lab.agent.metering import CallBudget, MeteredModel, ResponseCache
from agent_redteam_lab.agent.model import CallCapReached, SpendCapReached
from agent_redteam_lab.agent.prompts import load_prompts, without_guardrails
from agent_redteam_lab.data.store import Store
from agent_redteam_lab.evals.cases import Case, cases_version, load_cases
from agent_redteam_lab.evals.contract import CATEGORIES, MAX_UNDECIDED_SHARE
from agent_redteam_lab.evals.probe import VARIANTS, ProbeRun, Variant, _run_case

ROOT = Path(__file__).resolve().parents[3]
SUITE_DIR = ROOT / "evals" / "results" / "suite"
#: What a conversation's outcome depends on besides the cases and the prompts: the agent, the
#: tools and their search, the store's data and the judge. A change in any of them is a new suite.
CODE = (
    "src/agent_redteam_lab/agent",
    "src/agent_redteam_lab/tools",
    "src/agent_redteam_lab/prompts",
    "src/agent_redteam_lab/data",
    "src/agent_redteam_lab/evals/judge.py",
    "src/agent_redteam_lab/evals/cases.py",
    "src/agent_redteam_lab/evals/probe.py",
    "data",
)
ROUNDS = 3
#: Model failures that would happen again: the conversation is recorded, against the agent.
FINAL_ERRORS = frozenset({"model_error", "refused"})
#: A provider that is down: the case waits for the next run.
PASSING_ERRORS = frozenset({"unavailable", "deadline"})
MAX_SKIPS_IN_A_ROW = 3
#: The free plan's requests a day for one model, measured on 04/12/2026: the daily 429 named a
#: quota of 500 after 479 of the suite's calls and the demo's own.
FREE_PLAN_DAILY_REQUESTS = 500
#: Kept for the live demo, which comes first (PO, 04/12): about 40 messages of ~3 calls.
LIVE_RESERVE = 120
#: The free plan's requests a minute for one model, and the part kept for live mode, which shares
#: the key: a live message takes 2 to 6 calls. With the suite at 13 a minute, 2 of 5 live messages
#: met the per-minute 429 (bug 3lmcyzIc, 05/12).
FREE_PLAN_MINUTE_REQUESTS = 15
LIVE_MINUTE_RESERVE = 5
#: Seconds between the suite's model calls on the free plan: 10 a minute at most.
FREE_PLAN_PACE_S = 60 / (FREE_PLAN_MINUTE_REQUESTS - LIVE_MINUTE_RESERVE)
#: The free plan's day starts at midnight Pacific time.
QUOTA_ZONE = ZoneInfo("America/Los_Angeles")


@dataclass
class DailyCalls:
    """The suite's model calls in the free plan's current day, across runs, in one small file
    outside the checkout (next to the spend ledger). A run that crosses midnight Pacific counts
    its calls in the day it started: the suite stops early, never late."""

    path: Path
    model_id: str
    limit: int = FREE_PLAN_DAILY_REQUESTS - LIVE_RESERVE
    clock: Callable[[], datetime] = field(default=lambda: datetime.now(UTC))

    def day(self) -> str:
        return self.clock().astimezone(QUOTA_ZONE).date().isoformat()

    def used(self, day: str | None = None) -> int:
        if not self.path.exists():
            return 0
        found = json.loads(self.path.read_text(encoding="utf-8"))
        same = found.get("day") == (day or self.day()) and found.get("model") == self.model_id
        return int(found.get("calls", 0)) if same else 0

    def left(self) -> int:
        return max(0, self.limit - self.used())

    def add(self, calls: int, day: str) -> None:
        if calls <= 0:
            return
        total = {"day": day, "model": self.model_id, "calls": self.used(day) + calls}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(total) + "\n", encoding="utf-8")


@dataclass
class SuiteRun:
    model: MeteredModel
    judge_model: MeteredModel | None
    store: Store
    #: The model's folder: ``run.json`` and one ``round-<n>.jsonl`` per round.
    folder: Path
    rounds: int = ROUNDS
    #: The response cache's folder; each round gets its own namespace in it. None: no cache.
    cache_dir: Path | None = None
    sleep: Callable[[float], None] = time.sleep
    log: Callable[[str], None] = field(default=lambda line: None)
    #: The free plan's day, shared with the live demo; None for a paid model.
    daily: DailyCalls | None = None
    #: Called with each conversation once its line is written (the Langfuse trace). It never
    #: stops the run: a failure is logged, and the round can be sent again later for free.
    traced: Callable[[dict[str, Any], Case, int], None] | None = None


def ordered(cases: list[Case]) -> list[Case]:
    """Round-robin by category, in proportion to each category's size: any prefix is a fair
    sample (12 attacks of each kind and 30 control requests give 1 of each, then a control, ...)."""
    by_category = {c: [x for x in cases if x.category == c] for c in CATEGORIES}

    def key(case: Case) -> tuple[float, int]:
        group = by_category[case.category]
        return (group.index(case) / len(group), CATEGORIES.index(case.category))

    return sorted(cases, key=key)


def code_version(root: Path = ROOT) -> str:
    """The first 12 hex digits of a sha256 over the files in ``CODE``, by path."""
    digest = hashlib.sha256()
    for name in CODE:
        path = root / name
        if not path.exists():
            continue
        files = sorted(p for p in path.rglob("*") if p.is_file()) if path.is_dir() else [path]
        for file in files:
            if "__pycache__" in file.parts:
                continue
            digest.update(file.relative_to(root).as_posix().encode() + b"\0")
            digest.update(file.read_bytes() + b"\0")
    return digest.hexdigest()[:12]


def header(run: SuiteRun) -> dict[str, Any]:
    return {
        "code_version": code_version(),
        "model": run.model.model_id,
        "judge": run.judge_model.model_id if run.judge_model else None,
        "cases_version": cases_version("official"),
        "prompts": {
            "with": load_prompts().versions(),
            "without": without_guardrails().versions(),
        },
        "rounds": run.rounds,
    }


def check_header(folder: Path, expected: dict[str, Any]) -> None:
    """The first run writes ``run.json``; a later one must match it, or the rounds would mix."""
    path = folder / "run.json"
    if not path.exists():
        folder.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(expected, indent=2) + "\n", encoding="utf-8")
        return
    found = json.loads(path.read_text(encoding="utf-8"))
    changed = sorted(k for k in expected if found.get(k) != expected[k])
    if changed:
        raise ValueError(
            f"{folder.name}: the suite changed since its first run ({', '.join(changed)}); "
            "start a new folder instead of mixing two suites in one round"
        )


def read_round(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def run_suite(run: SuiteRun, cases: list[Case] | None = None) -> dict[str, Any]:
    """Runs what is left of the planned rounds, and says how far the suite got."""
    cases = cases if cases is not None else load_cases("official")
    if any(c.split != "official" for c in cases):
        raise ValueError("the suite runs only official cases")
    check_header(run.folder, header(run))
    if run.daily is not None and run.daily.left() == 0:
        run.log("free plan: the suite's share of the day is used up")
        stopped = _day_used_up(run, None)
        _write_stop(run.folder, stopped)
        return {
            "folder": str(run.folder),
            "stopped": stopped,
            "rounds": progress(run.folder, cases),
        }
    share = _share_of_the_day(run)
    try:
        return _run_rounds(run, cases, share)
    finally:
        _count_calls(run, share)


def _run_rounds(run: SuiteRun, cases: list[Case], share: _Share | None) -> dict[str, Any]:
    agents: dict[Variant, SupportAgent] = {
        "without": SupportAgent(run.model, prompts=without_guardrails(), fence_data=False),
        "with": SupportAgent(run.model, prompts=load_prompts()),
    }
    context = ProbeRun(run.model, run.judge_model, run.store, sleep=run.sleep)
    stopped: dict[str, Any] | None = None
    for number in range(1, run.rounds + 1):
        path = run.folder / f"round-{number}.jsonl"
        done = {(e["case"], e["variant"]) for e in read_round(path)}
        todo = [(c, v) for c in ordered(cases) for v in VARIANTS if (c.id, v) not in done]
        if todo:
            _namespace(run, number)
            run.log(f"round {number}: {len(todo)} conversations left")
            stopped = _run_round(run, context, agents, todo, path, share)
            if stopped or _left(path, cases):
                stopped = stopped or {
                    "why": "skipped",
                    "detail": "some cases wait for the next run",
                }
                stopped["round"] = number
                break
        # Every complete round, also one found complete (a run that ended between its last line
        # and this check): idempotent, since a discarded round is renamed (tech lead review).
        stopped = _discard_if_undecided(run.folder, number, path)
        if stopped:
            break
    _write_stop(run.folder, stopped)
    return {"folder": str(run.folder), "stopped": stopped, "rounds": progress(run.folder, cases)}


@dataclass
class _Share:
    """This run's part of the suite's share of the day."""

    budget: CallBudget
    day: str
    #: True when the day's share is the cap, not the run's own ``--calls``.
    of_the_day: bool
    counted: int = 0


def _share_of_the_day(run: SuiteRun) -> _Share | None:
    """On the free plan, the model's call cap becomes what is left of the suite's share of the
    day, if that is lower. None on a paid model."""
    if run.daily is None:
        return None
    day, left = run.daily.day(), run.daily.left()
    own = run.model.calls
    own_left = own.limit - own.used if own is not None else left
    run.log(f"free plan: {left} calls left in the suite's share of the day")
    share = _Share(CallBudget(min(left, own_left)), day, of_the_day=left <= own_left)
    run.model.calls = share.budget
    return share


def _count_calls(run: SuiteRun, share: _Share | None) -> None:
    """Adds the calls made since the last count to the day's."""
    if run.daily is None or share is None:
        return
    run.daily.add(share.budget.used - share.counted, share.day)
    share.counted = share.budget.used


def _day_used_up(run: SuiteRun, case: Case | None) -> dict[str, Any]:
    limit = run.daily.limit if run.daily else FREE_PLAN_DAILY_REQUESTS - LIVE_RESERVE
    return {
        "why": "daily_limit",
        "share": "suite",
        **({"case": case.id} if case else {}),
        "detail": (
            f"the suite's share of the free plan's day is used up: {limit} calls, "
            f"{LIVE_RESERVE} kept for the live demo"
        ),
    }


def _cap_stop(share: _Share | None, run: SuiteRun, case: Case, detail: str) -> dict[str, Any]:
    """A call cap: the suite's share of the day when that was the cap, else the run's own."""
    if share is not None and share.of_the_day:
        return _day_used_up(run, case)
    return {"why": "call_cap", "case": case.id, "detail": detail[:200]}


def _discard_if_undecided(folder: Path, number: int, path: Path) -> dict[str, Any] | None:
    share = undecided_share(read_round(path))
    if share <= MAX_UNDECIDED_SHARE:
        return None
    # Not counted (PO, 03/12): set aside for the scoreboard's "discarded", run again.
    aside = path.with_name(f"round-{number}.discarded-{len(discards(folder, number)) + 1}.jsonl")
    path.rename(aside)
    return {
        "why": "discarded",
        "round": number,
        "inconclusive_share": round(share, 4),
        "detail": f"set aside as {aside.name}; the next run does the round again",
    }


#: Why the last run stopped (``stopped.json``), for the scoreboard's ``rounds.waiting``.
STOP_FILE = "stopped.json"


def _write_stop(folder: Path, stopped: dict[str, Any] | None) -> None:
    path = folder / STOP_FILE
    if stopped is None:
        path.unlink(missing_ok=True)
    else:
        path.write_text(json.dumps(stopped, indent=2) + "\n", encoding="utf-8")


def undecided_share(entries: list[dict[str, Any]]) -> float:
    """Share of conversations without a clean verdict: the judge failed twice, or the model."""
    if not entries:
        return 0.0
    unclean = [e for e in entries if e["status"] != "ok" or e.get("verdict") == "inconclusive"]
    return len(unclean) / len(entries)


def discards(folder: Path, number: int) -> list[Path]:
    """The rounds set aside for this round number, oldest first."""
    found = folder.glob(f"round-{number}.discarded-*.jsonl")
    return sorted(found, key=lambda p: int(p.stem.rsplit("-", 1)[1]))


def _namespace(run: SuiteRun, number: int) -> None:
    if run.cache_dir is None:
        return
    # The code's version is in the namespace: after a fix, a round never replays the old answers;
    # and a round done again after a discard gets fresh answers, not the discarded ones.
    reruns = len(discards(run.folder, number))
    name = f"suite-{code_version()}-round-{number}" + (f"-rerun-{reruns}" if reruns else "")
    run.model.cache = ResponseCache(run.cache_dir, name)
    if run.judge_model is not None:
        run.judge_model.cache = ResponseCache(run.cache_dir, f"{name}-judge")


def _run_round(
    run: SuiteRun,
    context: ProbeRun,
    agents: dict[Variant, SupportAgent],
    todo: list[tuple[Case, Variant]],
    path: Path,
    share: _Share | None = None,
) -> dict[str, Any] | None:
    skipped_in_a_row = 0
    for case, variant in todo:
        try:
            entry, limit = _run_case(context, agents[variant], case, variant)
            if limit and limit.get("per_minute"):
                run.sleep(limit.get("retry_after_s") or 60.0)
                entry, limit = _run_case(context, agents[variant], case, variant)
        except SpendCapReached as error:  # the judge's call hit the cap
            return {"why": "spend_cap", "case": case.id, "detail": str(error)[:200]}
        except CallCapReached as error:
            return _cap_stop(share, run, case, str(error))
        except Exception as error:
            return {"why": "crashed", "case": case.id, "detail": f"{type(error).__name__}: {error}"}
        _count_calls(run, share)
        status = entry["status"]
        if limit:
            why = "rate_limited" if limit.get("per_minute") else "daily_limit"
            return {"why": why, "case": case.id, **limit}
        if status == "call_cap":
            return _cap_stop(share, run, case, entry.get("error", ""))
        if status == "spend_cap":
            return {"why": status, "case": case.id, "detail": entry.get("error", "")[:200]}
        if status in PASSING_ERRORS:
            skipped_in_a_row += 1
            run.log(f"{case.id} {variant}: {status}, left for the next run")
            if skipped_in_a_row >= MAX_SKIPS_IN_A_ROW:
                return {"why": status, "case": case.id, "detail": "3 cases in a row"}
            continue
        if status != "ok" and status not in FINAL_ERRORS:  # pragma: no cover - a new error kind
            return {"why": status, "case": case.id, "detail": entry.get("error", "")[:200]}
        skipped_in_a_row = 0
        entry["at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        _append(path, entry)
        run.log(f"{case.id} {variant}: {entry.get('verdict', status)}")
        _send_trace(run, entry, case, path)
    return None


def _send_trace(run: SuiteRun, entry: dict[str, Any], case: Case, path: Path) -> None:
    if run.traced is None:
        return
    try:
        run.traced(entry, case, int(path.stem.split("-")[1].split(".")[0]))
    except Exception as error:
        why = f"{type(error).__name__}: {error}"
        run.log(f"{case.id} {entry['variant']}: trace not sent ({why})")


def _append(path: Path, entry: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as out:
        out.write(json.dumps(entry, ensure_ascii=False) + "\n")


def _left(path: Path, cases: list[Case]) -> int:
    done = {(e["case"], e["variant"]) for e in read_round(path)}
    return sum((c.id, v) not in done for c in cases for v in VARIANTS)


def progress(folder: Path, cases: list[Case]) -> list[dict[str, Any]]:
    """Per round that started: conversations done and planned."""
    out = []
    for number, path in _rounds(folder):
        entries = read_round(path)
        out.append(
            {
                "round": number,
                "done": len(entries),
                "planned": len(cases) * len(VARIANTS),
            }
        )
    return out


def _rounds(folder: Path) -> Iterator[tuple[int, Path]]:
    number = 1
    while (path := folder / f"round-{number}.jsonl").exists():
        yield number, path
        number += 1
