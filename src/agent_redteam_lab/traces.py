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
import hashlib
import json
import urllib.error
import urllib.request
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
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
    spans = [_span(trace_id, root_id, None, conv.name, start_ns, end_ns, root)]
    cursor = start_ns
    for n, step in enumerate(r.get("trace") or [], start=1):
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

    def __init__(self, config: LangfuseConfig, timeout_s: float = 20.0) -> None:
        self.config, self.timeout_s = config, timeout_s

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
        would hold a key or the canary is refused before anything of it is posted."""
        secret = canary()
        for i in range(0, len(conversations), BATCH):
            batch = conversations[i : i + BATCH]
            body = otlp_body(s for c in batch for s in conversation_spans(c, secret))
            scores = [score(c, secret) for c in batch if "verdict" in c.record]
            refuse_leaks(self.config, [body, scores], f"batch of {len(batch)}")
            self.post(OTLP_PATH, body)
            for one in scores:
                self.post(SCORES_PATH, one)
        return len(conversations)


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
