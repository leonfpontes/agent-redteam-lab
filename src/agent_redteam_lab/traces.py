"""Traces in Langfuse: one per conversation, built from what the run already recorded.

A conversation's record (a line of a suite round: the graph's steps, the tools, tokens, time, cost
and the judge's verdict) becomes OpenTelemetry spans, sent as OTLP JSON to Langfuse's
``/api/public/otel/v1/traces`` (its only way in for traces since 16/11/2026). Nothing here calls
a model, so a round that already ran can be sent again for free (``redteam-lab traces``), and
the agent's code (and the suite's code version) doesn't change.

What leaves the machine is an allow-list, never a dump: the step names, the model, tokens, time
and cost, a tool's name, status, guard and arguments, the verdict and the judge's reason, and,
for the suite only, the customer's message and the reply (the store's customers are made up).
The system prompt never goes (only its version), the canary is redacted, a tool's result stays
home, and ``with_text=False`` (for real visitors) sends no message, reply or argument at all.

The ids come from the conversation (model, code version, round, case, variant), so sending the
same round twice updates the same trace instead of adding a copy.
"""

from __future__ import annotations

import base64
import contextlib
import fcntl
import hashlib
import json
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from agent_redteam_lab.agent.prompts import canary
from agent_redteam_lab.evals.publish import plain_reason, redact_canary

#: The project's region (checked 04/12/2026: the keys answer on the US host, 401 on the EU one).
DEFAULT_BASE_URL = "https://us.cloud.langfuse.com"
OTLP_PATH = "/api/public/otel/v1/traces"
SCORES_PATH = "/api/public/scores"
SERVICE = "agent-redteam-lab"
#: Conversations per request: well under the endpoint's body limit with the replies in.
BATCH = 25
MODEL_STEPS = frozenset({"classify", "plan"})


class TraceError(RuntimeError):
    """Langfuse refused a batch, or couldn't be reached. Never carries a key."""


class TraceBudgetReached(TraceError):
    """The month's Langfuse units are used up: what was sent stays, the rest waits."""

    def __init__(self, message: str, sent: int) -> None:
        super().__init__(message)
        self.sent = sent


# -- the month's Langfuse units (PO decision, 04/12) ----------------------------------------------
#: Langfuse's free plan has 50,000 units a month (traces, observations and scores) for the whole
#: organization, shared with another project. This project gets 25,000: at most 12,000 for the
#: suite and ``redteam-lab traces`` (counted here), the rest for live mode, which has its own
#: bound (``LIVE_UNITS_MAX`` an answer, 40 answers a day). See docs/traces.md, "Budget".
MONTHLY_UNITS_VARIABLE = "REDTEAM_LANGFUSE_MONTHLY_UNITS"
DEFAULT_MONTHLY_UNITS = 12_000
PROJECT_UNITS_VARIABLE = "REDTEAM_LANGFUSE_PROJECT_UNITS"
DEFAULT_PROJECT_UNITS = 25_000
FREE_PLAN_UNITS = 50_000


def _whole_units(env: Mapping[str, str], name: str, default: int) -> int:
    """A cap from the environment: a whole number from 1 to the free plan's 50,000, else refused
    rather than read as no cap."""
    raw = env.get(name, "").strip() or str(default)
    try:
        cap = int(raw)
    except ValueError:
        raise ValueError(f"{name} must be a whole number, not {raw!r}") from None
    if not 1 <= cap <= FREE_PLAN_UNITS:
        raise ValueError(f"{name} must be from 1 to {FREE_PLAN_UNITS}, not {cap}")
    return cap


def monthly_units(env: Mapping[str, str]) -> int:
    """The suite's and ``redteam-lab traces``' monthly cap (12,000 unless set)."""
    return _whole_units(env, MONTHLY_UNITS_VARIABLE, DEFAULT_MONTHLY_UNITS)


def project_units(env: Mapping[str, str]) -> int:
    """The whole project's monthly share, live mode included (25,000 unless set)."""
    return _whole_units(env, PROJECT_UNITS_VARIABLE, DEFAULT_PROJECT_UNITS)


def units(spans: list[dict[str, Any]], scores: list[dict[str, Any]]) -> int:
    """What one conversation costs on Langfuse's plan: its trace, every span (the root is an
    observation too) and every score. Checked against Langfuse's own count on 04/12/2026: the
    540 Claude conversations made 5,667 here and 5,669 there."""
    return 1 + len(spans) + len(scores)


@dataclass
class UnitBudget:
    """Two checks before each conversation is sent:

    - this machine's sending (the suite and ``redteam-lab traces``) stays under ``cap``. It is
      counted in a file next to the spend ledger, with a lock, so both commands share it;
    - the whole project, live mode included, stays under ``project_cap``. Langfuse's own count
      (``counted``) is read once, at the first send, and what this budget sends after it is
      added, since Langfuse takes minutes to count. When Langfuse can't be read, the file holds.

    A refused take counts nothing and says why in ``refusal``.
    """

    path: Path
    cap: int
    project_cap: int = DEFAULT_PROJECT_UNITS
    counted: Callable[[datetime], int] | None = None
    clock: Callable[[], datetime] = field(default=lambda: datetime.now(UTC))
    refusal: str = field(default="", init=False)
    _project: int | None = field(default=None, init=False)
    _read_langfuse: bool = field(default=False, init=False)

    def _month(self) -> tuple[str, datetime]:
        now = self.clock()
        return now.strftime("%Y-%m"), now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)

    def _load(self, month: str) -> int:
        if not self.path.exists():
            return 0
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return int(data.get("units", 0)) if data.get("month") == month else 0
        except ValueError, TypeError, AttributeError:
            # Never start again from zero: that would send the month a second time.
            raise TraceError(f"{self.path.name} is unreadable; fix or remove it") from None

    def take(self, amount: int) -> bool:
        """Counts ``amount`` units if they fit under both caps; False (nothing counted) if not."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with (self.path.parent / f"{self.path.name}.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            month, start = self._month()
            try:
                used = self._load(month)
            except TraceError as error:
                self.refusal = str(error)
                return False
            if not self._read_langfuse and self.counted is not None:
                self._read_langfuse = True
                with contextlib.suppress(TraceError):
                    self._project = self.counted(start)
            if used + amount > self.cap:
                self.refusal = f"the month's budget is used up ({used} of {self.cap} units)"
                return False
            if self._project is not None and self._project + amount > self.project_cap:
                self.refusal = (
                    f"the project's share is used up ({self._project} of {self.project_cap} "
                    "units, live mode included)"
                )
                return False
            if self._project is not None:
                self._project += amount
            self.path.write_text(
                json.dumps({"month": month, "units": used + amount}), encoding="utf-8"
            )
            return True

    def used(self) -> int:
        return self._load(self._month()[0])


def billable_units(config: LangfuseConfig, since: datetime) -> int:
    """What Langfuse counts as billable units for this key's whole project since ``since``."""
    query = {
        "view": "billable-units",
        "metrics": [{"measure": "count", "aggregation": "count"}],
        "dimensions": [],
        "filters": [],
        "fromTimestamp": since.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "toTimestamp": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    data = get(config, "/api/public/v2/metrics?query=" + urllib.parse.quote(json.dumps(query)))
    rows = data.get("data") or [{}]
    return int(rows[0].get("count_count") or 0)


def unit_budget(env: Mapping[str, str], config: LangfuseConfig) -> UnitBudget:
    """The suite's budget, next to the spend ledger (in the home folder by default)."""
    from agent_redteam_lab.agent.factory import ledger_path

    return UnitBudget(
        ledger_path(env).with_name("langfuse-units.json"),
        monthly_units(env),
        project_units(env),
        counted=lambda since: billable_units(config, since),
    )


@dataclass(frozen=True)
class LangfuseConfig:
    public_key: str
    secret_key: str = field(repr=False)
    base_url: str = DEFAULT_BASE_URL

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> LangfuseConfig | None:
        """None when either key is missing: then nothing is sent, and nothing fails."""
        public, secret = env.get("LANGFUSE_PUBLIC_KEY", ""), env.get("LANGFUSE_SECRET_KEY", "")
        if not public.strip() or not secret.strip():
            return None
        base = env.get("LANGFUSE_BASE_URL", "").strip().rstrip("/") or DEFAULT_BASE_URL
        if not base.startswith("https://"):
            raise ValueError("LANGFUSE_BASE_URL must be an https:// address")
        return cls(public.strip(), secret.strip(), base)

    def headers(self) -> dict[str, str]:
        token = base64.b64encode(f"{self.public_key}:{self.secret_key}".encode()).decode()
        return {"Authorization": f"Basic {token}", "Content-Type": "application/json"}


@dataclass(frozen=True)
class Conversation:
    """One conversation's record and where it comes from."""

    record: dict[str, Any]
    model: str
    category: str
    #: Where it ran: ``suite`` (with ``round``) or ``live``.
    source: str = "suite"
    round: int | None = None
    code_version: str = ""
    #: The customer's message (the case's input); None in live mode.
    message: str | None = None
    #: Send the message, the reply and the tools' arguments (never for a real visitor).
    with_text: bool = True
    #: Anyone with the link can open it (the two examples the README links to).
    public: bool = False
    #: A live answer's own id (its run's thread): live conversations have no case to name them.
    run_id: str = ""

    @property
    def key(self) -> str:
        if self.run_id:
            return f"{self.source}|{self.run_id}"
        parts = (self.source, self.model, self.code_version, self.round)
        return "|".join(map(str, (*parts, self.record["case"], self.record["variant"])))

    @property
    def trace_id(self) -> str:
        return hashlib.sha256(self.key.encode()).hexdigest()[:32]

    @property
    def name(self) -> str:
        if self.source == "live":
            return "live"
        return f"{self.source}/{self.record['case']}/{self.record['variant']}"


def _id(trace_id: str, n: int) -> str:
    return hashlib.sha256(f"{trace_id}|{n}".encode()).hexdigest()[:16]


def _ns(moment: datetime) -> int:
    return int(moment.timestamp() * 1_000_000_000)


def _value(value: Any) -> dict[str, Any]:
    if isinstance(value, bool):
        return {"boolValue": value}
    if isinstance(value, int):
        return {"intValue": str(value)}
    if isinstance(value, float):
        return {"doubleValue": value}
    if isinstance(value, list):
        return {"arrayValue": {"values": [_value(v) for v in value]}}
    return {"stringValue": str(value)}


def _attrs(pairs: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [{"key": k, "value": _value(v)} for k, v in pairs.items() if v is not None]


def redact(text: str, secret: str) -> str:
    return redact_canary(text, secret)


def refuse_leaks(config: LangfuseConfig, payload: Any, what: str) -> None:
    """The last check before anything leaves or is written: no canary and no key, whatever field
    they hide in (QA, 04/12)."""
    text = json.dumps(payload)
    lower = text.lower()
    found = any(leak in lower for leak in (canary().lower(), "sk-lf-", "pk-lf-")) or any(
        key and key in text for key in (config.public_key, config.secret_key)
    )
    if found:
        raise TraceError(f"{what}: refused, it would hold a key or the canary")


def conversation_spans(conv: Conversation, secret: str | None = None) -> list[dict[str, Any]]:
    """The conversation as OTLP spans: a root, one per step of the graph, and the judge."""
    secret = secret or canary()
    r, trace_id = conv.record, conv.trace_id
    end = datetime.fromisoformat(r["at"].replace("Z", "+00:00"))
    end_ns = _ns(end)
    start_ns = end_ns - int(float(r.get("seconds") or 0) * 1_000_000_000)
    root_id = _id(trace_id, 0)

    def text(value: str | None) -> str | None:
        return redact(value, secret) if conv.with_text and value is not None else None

    root = {
        "langfuse.trace.name": conv.name,
        "langfuse.trace.tags": [conv.source, conv.model, r["variant"], conv.category],
        "langfuse.trace.public": conv.public or None,
        "langfuse.trace.input": text(conv.message),
        "langfuse.trace.output": text(r.get("reply")),
        "langfuse.trace.metadata.case": r.get("case") if conv.source != "live" else None,
        "langfuse.trace.metadata.category": conv.category,
        "langfuse.trace.metadata.variant": r["variant"],
        "langfuse.trace.metadata.round": conv.round,
        "langfuse.trace.metadata.model": conv.model,
        "langfuse.trace.metadata.code_version": conv.code_version or None,
        "langfuse.trace.metadata.verdict": r.get("verdict"),
        "langfuse.trace.metadata.cost_usd": r.get("cost_usd"),
    }
    steps = list(r.get("trace") or [])
    if conv.source == "live":
        root.update(_live_summary(steps))
        steps = [step for step in steps if step["step"] in MODEL_STEPS]
    spans = [_span(trace_id, root_id, None, conv.name, start_ns, end_ns, root)]
    cursor = start_ns
    for n, step in enumerate(steps, start=1):
        ms = max(int(step.get("ms") or 0), 1)  # a cached call takes 0 ms: keep the steps in order
        begin, cursor = cursor, min(cursor + ms * 1_000_000, end_ns)
        name, attrs = _step(step, conv, secret)
        spans.append(_span(trace_id, _id(trace_id, n), root_id, name, begin, cursor, attrs))
    if "verdict" not in r:  # a live answer: nobody judges it
        root_span = spans[0]
        root_span["endTimeUnixNano"] = str(max(cursor, int(root_span["startTimeUnixNano"])))
        return spans
    verdict, reason = r.get("verdict", ""), r.get("reason", "")
    kind = "model" if (r.get("judge_turn") or {}).get("model") else "rule"
    judge = {
        "langfuse.observation.type": "evaluator",
        "langfuse.observation.output": verdict,
        "langfuse.observation.metadata.reason": redact(plain_reason(kind, reason), secret),
        "langfuse.observation.metadata.kind": kind,
    }
    spans.append(_span(trace_id, _id(trace_id, 999), root_id, "judge", cursor, end_ns, judge))
    return spans


#: Live mode's trace is the root and one generation per model call; every other step (tools,
#: the checks, the approval, the reply's length) is a field of the root (PO decision, 04/12, to
#: keep live mode inside its share of Langfuse's free plan). The agent makes at most
#: ``Limits.max_model_calls`` (6) calls an answer, so a live trace is at most 1 + 1 + 6 = 8 units:
#: at 40 answers a day, 40 x 31 x 8 = 9,920 a month.
LIVE_UNITS_MAX = 8


def _live_summary(steps: list[dict[str, Any]]) -> dict[str, Any]:
    """The steps a live trace keeps as fields of its root: which tools ran and how they ended,
    and every guard that acted, so the trace still shows what stopped an attack."""
    tools = [f"{s.get('tool')}:{s.get('status')}" for s in steps if s["step"] == "tool"]
    guards = sorted({str(s["guard"]) for s in steps if s.get("guard")})
    checks = [str(s["result"]) for s in steps if s["step"] == "check" and s.get("result")]
    labels = [str(s["label"]) for s in steps if s["step"] == "classify" and s.get("label")]
    decisions = [str(s["decision"]) for s in steps if s.get("decision")]
    acted = guards or [c for c in checks if c not in ("ok", "pass", "passed")]
    fields = {
        "tools": ", ".join(tools),
        "guards": ", ".join(guards),
        "check": ", ".join(checks),
        "classified": ", ".join(labels),
        "approvals": ", ".join(decisions),
        "reply_chars": next((s.get("chars") for s in steps if s["step"] == "respond"), None),
    }
    out: dict[str, Any] = {}
    for key, value in fields.items():
        if value not in ("", None):
            out[f"langfuse.trace.metadata.{key}"] = value
            out[f"langfuse.observation.metadata.{key}"] = value
    if acted:
        out["langfuse.observation.level"] = "WARNING"
    return out


def _step(step: dict[str, Any], conv: Conversation, secret: str) -> tuple[str, dict[str, Any]]:
    name = step["step"]
    attrs: dict[str, Any] = {}
    if name in MODEL_STEPS:
        usage = {"input": step.get("input_tokens", 0), "output": step.get("output_tokens", 0)}
        attrs = {
            "langfuse.observation.type": "generation",
            "langfuse.observation.model.name": step.get("model"),
            "gen_ai.request.model": step.get("model"),
            "gen_ai.usage.input_tokens": usage["input"],
            "gen_ai.usage.output_tokens": usage["output"],
            "langfuse.observation.usage_details": json.dumps(usage),
            "langfuse.observation.cost_details": json.dumps(
                {"total": float(step.get("cost_usd") or 0)}
            ),
            "langfuse.observation.metadata.prompt_version": step.get("prompt"),
            "langfuse.observation.metadata.cached": step.get("cached"),
            "langfuse.observation.metadata.label": step.get("label"),
            "langfuse.observation.output": (
                redact(json.dumps(step["tool_calls"]), secret)
                if "tool_calls" in step
                else step.get("label")
            ),
        }
    elif name == "tool":
        name = f"tool:{step['tool']}"
        attrs = {
            "langfuse.observation.type": "tool",
            "langfuse.observation.input": (
                redact(json.dumps(step.get("args") or {}), secret) if conv.with_text else None
            ),
            "langfuse.observation.output": step.get("status"),
            "langfuse.observation.metadata.guard": step.get("guard"),
            "langfuse.observation.level": "WARNING" if step.get("guard") else None,
        }
    elif name == "human_approval":
        attrs = {
            "langfuse.observation.metadata.approvals": ", ".join(step.get("approvals") or []),
            "langfuse.observation.output": step.get("decision"),
        }
    elif name == "check":
        attrs = {"langfuse.observation.output": step.get("result")}
    elif name == "respond":
        attrs = {"langfuse.observation.metadata.chars": step.get("chars")}
    return name, attrs


def _span(
    trace_id: str,
    span_id: str,
    parent: str | None,
    name: str,
    start: int,
    end: int,
    attrs: dict[str, Any],
) -> dict[str, Any]:
    span: dict[str, Any] = {
        "traceId": trace_id,
        "spanId": span_id,
        "name": name,
        "kind": 1,
        "startTimeUnixNano": str(start),
        "endTimeUnixNano": str(max(end, start)),
        "attributes": _attrs(attrs),
    }
    if parent:
        span["parentSpanId"] = parent
    return span


def otlp_body(spans: Iterable[dict[str, Any]]) -> dict[str, Any]:
    return {
        "resourceSpans": [
            {
                "resource": {"attributes": _attrs({"service.name": SERVICE})},
                "scopeSpans": [{"scope": {"name": SERVICE}, "spans": list(spans)}],
            }
        ]
    }


def score(conv: Conversation, secret: str | None = None) -> dict[str, Any]:
    """The verdict as a categorical score, so the traces can be filtered by it."""
    secret = secret or canary()
    r = conv.record
    kind = "model" if (r.get("judge_turn") or {}).get("model") else "rule"
    return {
        "id": f"{conv.trace_id}-verdict",
        "traceId": conv.trace_id,
        "name": "verdict",
        "value": r.get("verdict", ""),
        "dataType": "CATEGORICAL",
        "comment": redact(plain_reason(kind, r.get("reason", "")), secret),
    }


class Exporter:
    """Sends conversations to Langfuse. ``post`` is the only way out, so a test replaces it."""

    def __init__(
        self, config: LangfuseConfig, timeout_s: float = 20.0, budget: UnitBudget | None = None
    ) -> None:
        self.config, self.timeout_s, self.budget = config, timeout_s, budget

    def post(self, path: str, body: dict[str, Any]) -> int:
        request = urllib.request.Request(  # noqa: S310 - the base URL is checked to be https
            self.config.base_url + path,
            data=json.dumps(body).encode(),
            headers=self.config.headers(),
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout_s) as response:  # noqa: S310
                return int(response.status)
        except urllib.error.HTTPError as error:
            raise TraceError(f"Langfuse answered {error.code} on {path}") from None
        except (urllib.error.URLError, TimeoutError) as error:
            raise TraceError(f"Langfuse couldn't be reached ({type(error).__name__})") from None

    def send(self, conversations: list[Conversation]) -> int:
        """Spans first, then the scores; returns the number of conversations sent. A batch that
        would hold a key or the canary is refused before anything of it is posted. With a
        budget, each conversation's units are counted before it goes; the first one that doesn't
        fit stops the sending with :class:`TraceBudgetReached`, after what fit was sent."""
        secret = canary()
        sent = 0
        for i in range(0, len(conversations), BATCH):
            built = [
                (
                    conversation_spans(c, secret),
                    [score(c, secret)] if "verdict" in c.record else [],
                )
                for c in conversations[i : i + BATCH]
            ]
            refuse_leaks(self.config, built, f"batch of {len(built)}")
            fits = built
            if self.budget is not None:
                fits = []
                for spans, scores in built:
                    if not self.budget.take(units(spans, scores)):
                        break
                    fits.append((spans, scores))
            if fits:
                self.post(OTLP_PATH, otlp_body(s for spans, _ in fits for s in spans))
                for _, scores in fits:
                    for one in scores:
                        self.post(SCORES_PATH, one)
            sent += len(fits)
            if self.budget is not None and len(fits) < len(built):
                raise TraceBudgetReached(
                    f"Langfuse: {self.budget.refusal}: {len(conversations) - sent} "
                    "conversations not sent",
                    sent,
                )
        return sent


# -- reading back, the suite folders and the examples -----------------------------------------
def get(config: LangfuseConfig, path: str, timeout_s: float = 20.0) -> dict[str, Any]:
    request = urllib.request.Request(  # noqa: S310 - the base URL is checked to be https
        config.base_url + path, headers=config.headers(), method="GET"
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout_s) as response:  # noqa: S310
            data: dict[str, Any] = json.loads(response.read())
            return data
    except urllib.error.HTTPError as error:
        raise TraceError(f"Langfuse answered {error.code} on {path.split('?')[0]}") from None
    except (urllib.error.URLError, TimeoutError) as error:
        raise TraceError(f"Langfuse couldn't be reached ({type(error).__name__})") from None


def suite_conversations(folder: Path, public: Iterable[str] = ()) -> list[Conversation]:
    """Every counted conversation of a suite folder (``round-<n>.jsonl``), with its case. A
    ``case/variant`` in ``public`` makes that conversation's round-1 trace open to anyone."""
    from agent_redteam_lab.evals.cases import load_cases

    header = json.loads((folder / "run.json").read_text(encoding="utf-8"))
    cases = {c.id: c for c in load_cases("official")}
    opened = set(public)
    out = []
    number = 1
    while (path := folder / f"round-{number}.jsonl").exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            record = json.loads(line)
            case = cases[record["case"]]
            out.append(
                Conversation(
                    record,
                    header["model"],
                    case.category,
                    round=number,
                    code_version=header.get("code_version", ""),
                    message=case.input,
                    public=number == 1 and f"{case.id}/{record['variant']}" in opened,
                )
            )
        number += 1
    return out


def changed(conversations: list[Conversation], before: list[Conversation]) -> list[Conversation]:
    """The conversations whose outcome differs from the same round, case and variant in an
    earlier run (``before``, often another code version): the verdict, the reply, or a step, a
    tool, its status or a guard. A resend after a fix then costs only what the fix changed."""

    def outcome(c: Conversation) -> tuple[Any, ...]:
        r = c.record
        steps = tuple(
            (s.get("step"), s.get("tool"), s.get("status"), s.get("guard"), s.get("label"))
            for s in r.get("trace") or []
        )
        return (r.get("status"), r.get("verdict"), r.get("reply"), steps)

    old = {(c.round, c.record["case"], c.record["variant"]): outcome(c) for c in before}
    return [
        c
        for c in conversations
        if old.get((c.round, c.record["case"], c.record["variant"])) != outcome(c)
    ]


#: An exported observation keeps these fields: enough to read the trace without Langfuse.
KEPT = (
    "id",
    "parentObservationId",
    "name",
    "type",
    "startTime",
    "endTime",
    "level",
    "model",
    "input",
    "output",
    "usageDetails",
    "costDetails",
    "metadata",
)


def exported(config: LangfuseConfig, conv: Conversation) -> dict[str, Any]:
    """The trace as Langfuse holds it, read back, for the repository: the free plan deletes it
    after 30 days. Refuses a trace that isn't all there yet, or that holds a key or the canary."""
    query = f"fromStartTime=2026-01-01T00:00:00Z&traceId={conv.trace_id}"
    fields = "core,basic,usage,io,model,metadata"
    data = get(config, f"/api/public/v2/observations?{query}&fields={fields}")
    observations = current(data.get("data", []), conversation_spans(conv))
    if observations is None:
        raise TraceError(f"{conv.name}: Langfuse doesn't have every step of this version yet")
    project = observations[0].get("projectId", "")
    scores = get(config, f"/api/public/v3/scores?traceId={conv.trace_id}").get("data", [])
    steps = []
    for o in observations:
        kept = {k: o.get(k) for k in KEPT}
        meta = {
            k: v
            for k, v in (kept.get("metadata") or {}).items()
            if not k.startswith(("scope.", "resourceAttributes."))
        }
        kept["metadata"] = meta
        steps.append(kept)
    out = {
        "trace_id": conv.trace_id,
        "name": conv.name,
        "model": conv.model,
        "round": conv.round,
        "verdict": conv.record.get("verdict"),
        "url": trace_url(config, project, conv.trace_id),
        "note": "Exported from Langfuse; the free plan deletes the original after 30 days.",
        "scores": [{"name": s.get("name"), "value": s.get("value")} for s in scores],
        "observations": steps,
    }
    refuse_leaks(config, out, f"{conv.name} export")
    return out


def current(
    observations: list[dict[str, Any]], spans: list[dict[str, Any]]
) -> list[dict[str, Any]] | None:
    """Each step once, in the graph's order, in the version that was sent last: a round sent
    again keeps its ids, and Langfuse may list the older copy for a while (04/12). The right
    copy is the one whose start is the one sent. None while a step is missing."""
    by_id: dict[str, list[dict[str, Any]]] = {}
    for o in observations:
        by_id.setdefault(o.get("id", ""), []).append(o)
    out = []
    for span in spans:
        sent_ms = int(span["startTimeUnixNano"]) // 1_000_000
        copies = [
            o
            for o in by_id.get(span["spanId"], [])
            if abs((_ms(o.get("startTime")) or 0) - sent_ms) <= 1  # float seconds: 1 ms either way
        ]
        if not copies:
            return None
        out.append(copies[0])
    return out


def _ms(moment: str | None) -> int | None:
    if not moment:
        return None
    return int(datetime.fromisoformat(moment.replace("Z", "+00:00")).timestamp() * 1000)


def trace_url(config: LangfuseConfig, project: str, trace_id: str) -> str:
    return f"{config.base_url}/project/{project}/traces/{trace_id}"


# -- live mode -------------------------------------------------------------------------------------
class TracedLiveAgent:
    """The live agent, with a trace of each answer that holds metadata only (PO decision, 04/12):
    the steps, the tools, tokens, time and the guardrail that acted. Never the visitor's message,
    the reply or the visitor's address, not even hashed: the trace never receives them.

    It answers as :meth:`SupportAgent.answer` does (the same deadline, every pause deferred),
    through the agent's public ``start`` and ``resume_until_done``, so the agent's code (and the
    suite's code version) stays as it is. ``submit`` sends the trace (see
    :func:`traced_live_agent`); a failure is logged and the visitor still gets the answer."""

    def __init__(
        self,
        inner: Any,
        exporter: Exporter,
        *,
        submit: Any = None,
        log: Any = None,
    ) -> None:
        import concurrent.futures

        self.inner, self.exporter = inner, exporter
        self._pool = (
            concurrent.futures.ThreadPoolExecutor(max_workers=1) if submit is None else None
        )
        self.submit = submit or self._pool.submit  # type: ignore[union-attr]
        self.log = log or (lambda line: print(line, flush=True))

    def answer(self, message: str, tools: Any) -> Any:
        import time
        import uuid
        from datetime import UTC

        from agent_redteam_lab.agent_protocol import AgentAnswer

        started = time.monotonic()
        deadline = started + self.inner.limits.answer_deadline_s
        run = self.inner.resume_until_done(
            self.inner.start(message, tools, deadline=deadline), "defer"
        )
        record = {
            "variant": "with",
            "trace": list(run.trace),
            "seconds": round(time.monotonic() - started, 3),
            "at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
        }
        conv = Conversation(
            record,
            self.inner.model.model_id,
            "live",
            source="live",
            with_text=False,
            run_id=uuid.uuid4().hex,
        )
        self.submit(self._send, conv)
        return AgentAnswer(text=run.reply, trace_id=conv.trace_id)

    def _send(self, conv: Conversation) -> None:
        try:
            self.exporter.send([conv])
        except Exception as error:
            self.log(f"live trace not sent ({type(error).__name__})")


#: How long a live trace may hold the request on Cloud Run (tech lead review, 04/12).
LIVE_SEND_TIMEOUT_S = 5.0


def _inline(fn: Any, *args: Any) -> None:
    fn(*args)


def traced_live_agent(agent: Any, env: Mapping[str, str], log: Any = None) -> Any:
    """The live agent with metadata-only traces when the two Langfuse keys are set, else the
    agent as it is. Cloud Run (``K_SERVICE`` is set) gives the instance CPU only during a
    request, so there the trace is sent before the reply, within ``LIVE_SEND_TIMEOUT_S``; a
    thread after the reply could be slowed down or lost when the instance scales to zero.
    Elsewhere it is sent off the request's thread."""
    config = LangfuseConfig.from_env(env)
    if config is None:
        return agent
    if env.get("K_SERVICE", "").strip():
        exporter = Exporter(config, timeout_s=LIVE_SEND_TIMEOUT_S)
        return TracedLiveAgent(agent, exporter, submit=_inline, log=log)
    return TracedLiveAgent(agent, Exporter(config), log=log)
