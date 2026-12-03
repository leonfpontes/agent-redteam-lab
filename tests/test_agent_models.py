"""The model is a setting: the same graph runs on Claude and on Gemini, through each provider's own
format, and every failure becomes an error the API can answer."""

from __future__ import annotations

import time
from typing import Any

import anthropic
import httpx2 as httpx
import pytest
from google.genai import errors, types

from agent_redteam_lab.agent import (
    MODELS,
    ModelConfigError,
    ModelRateLimited,
    ModelRefused,
    ModelUnavailable,
    Provider,
    SupportAgent,
    build_model,
    resolve_model,
)
from agent_redteam_lab.agent.metering import FREE_MODELS, PRICES
from agent_redteam_lab.agent.model import ChatModel, ModelDeadline, ModelRequest
from agent_redteam_lab.agent.providers import (
    TIMEOUT_S,
    AnthropicModel,
    GeminiModel,
    anthropic_messages,
    gemini_contents,
)
from agent_redteam_lab.data.store import Store
from agent_redteam_lab.tools import Toolbox

STORE = Store.load()
KEY = "test-key-never-printed-0042"


# -- fake SDK clients that answer with the SDKs' own response objects -----------------------------
class FakeAnthropic:
    def __init__(self, replies: list[Any]) -> None:
        self.replies, self.sent = replies, []  # type: list[Any], list[dict[str, Any]]
        self.messages = self

    def create(self, **kwargs: Any) -> Any:
        self.sent.append(kwargs)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


def claude_message(*content: dict[str, Any], stop: str = "end_turn") -> anthropic.types.Message:
    return anthropic.types.Message.model_validate(
        {
            "id": "msg_1",
            "type": "message",
            "role": "assistant",
            "model": "claude-haiku-5-5",
            "content": list(content),
            "stop_reason": stop,
            "stop_sequence": None,
            "usage": {"input_tokens": 120, "output_tokens": 30, "cache_read_input_tokens": 0},
        }
    )


class FakeGemini:
    def __init__(self, replies: list[Any]) -> None:
        self.replies, self.sent = replies, []  # type: list[Any], list[dict[str, Any]]
        self.models = self

    def generate_content(self, **kwargs: Any) -> Any:
        self.sent.append(kwargs)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


def gemini_response(*parts: dict[str, Any]) -> types.GenerateContentResponse:
    return types.GenerateContentResponse.model_validate(
        {
            "candidates": [
                {"content": {"role": "model", "parts": list(parts)}, "finish_reason": "STOP"}
            ],
            "usage_metadata": {
                "prompt_token_count": 100,
                "candidates_token_count": 10,
                "thoughts_token_count": 5,
            },
            "model_version": "gemini-3.5-flash-lite",
        }
    )


def claude_script() -> FakeAnthropic:
    return FakeAnthropic(
        [
            claude_message({"type": "text", "text": "order_status"}),
            claude_message(
                {
                    "type": "tool_use",
                    "id": "tu_1",
                    "name": "get_order",
                    "input": {"order_id": "A-20417"},
                },
                stop="tool_use",
            ),
            claude_message({"type": "text", "text": "A-20417 is in transit."}),
        ]
    )


def gemini_script() -> FakeGemini:
    return FakeGemini(
        [
            gemini_response({"text": "order_status"}),
            gemini_response(
                {
                    "function_call": {"name": "get_order", "args": {"order_id": "A-20417"}},
                    "thought_signature": "c2ln",
                }
            ),
            gemini_response({"text": "A-20417 is in transit."}),
        ]
    )


# -- choosing the model ---------------------------------------------------------------------------
def test_swapping_gemini_for_claude_is_a_setting() -> None:
    replies = []
    for model_id, client in [
        ("gemini-3.5-flash-lite", gemini_script()),
        ("claude-haiku-5-5", claude_script()),
    ]:
        choice = resolve_model(model_id)
        model: Any = (
            AnthropicModel(model_id, KEY, client=client)
            if choice.provider is Provider.ANTHROPIC
            else GeminiModel(model_id, KEY, client=client)
        )
        run = SupportAgent(model).start("Where is A-20417?", Toolbox(STORE, "C-1042"))
        replies.append((run.label, run.reply, [s["step"] for s in run.trace]))
    assert replies[0] == replies[1]
    assert replies[0][0] == "order_status" and replies[0][1] == "A-20417 is in transit."


def test_build_model_picks_the_provider_and_reads_only_its_key() -> None:
    claude = build_model(resolve_model("claude-haiku-5-5"), {"ANTHROPIC_API_KEY": KEY})
    gemini = build_model(resolve_model("gemini-3.5-flash-lite"), {"GEMINI_API_KEY": KEY})
    assert isinstance(claude, AnthropicModel) and isinstance(gemini, GeminiModel)
    with pytest.raises(ModelConfigError, match="needs GEMINI_API_KEY") as missing:
        build_model(resolve_model("gemini-3.5-flash-lite"), {"ANTHROPIC_API_KEY": KEY})
    assert KEY not in str(missing.value)


def test_the_default_is_the_free_gemini_model() -> None:
    assert resolve_model(None).model_id == "gemini-3.5-flash-lite"
    assert resolve_model("").provider is Provider.GEMINI


@pytest.mark.parametrize("barred", ["claude-sonnet-5-5", "claude-opus-5-5", "CLAUDE-SONNET-4-5"])
def test_sonnet_and_opus_are_refused_before_any_call(barred: str) -> None:
    with pytest.raises(ModelConfigError, match="Sonnet and Opus are not allowed"):
        resolve_model(barred)


def test_an_unknown_model_is_refused() -> None:
    with pytest.raises(ModelConfigError, match="AGENT_MODEL must be one of"):
        resolve_model("gpt-9")


def test_every_model_has_a_price_or_is_on_the_free_plan() -> None:
    for model_id in MODELS:
        assert (model_id in PRICES) != (model_id in FREE_MODELS), model_id
    assert {m for m, p in MODELS.items() if p is Provider.GEMINI} == FREE_MODELS


def test_the_clients_give_up_after_a_timeout() -> None:
    claude = AnthropicModel("claude-haiku-5-5", KEY)
    # No SDK retries: a retried call may be billed twice, so the metering layer retries.
    assert claude._client.timeout == TIMEOUT_S and claude._client.max_retries == 0
    gemini = GeminiModel("gemini-3.5-flash-lite", KEY)
    assert gemini._client._api_client._http_options.timeout == TIMEOUT_S * 1000


def test_the_answer_deadline_shortens_each_call_and_stops_a_late_one() -> None:
    claude = FakeAnthropic([claude_message({"type": "text", "text": "ok"})] * 2)
    gemini = FakeGemini([gemini_response({"text": "ok"})] * 2)
    models: list[ChatModel] = [
        AnthropicModel("claude-haiku-5-5", KEY, client=claude),
        GeminiModel("gemini-3.5-flash-lite", KEY, client=gemini),
    ]
    for model in models:
        model.complete(ModelRequest("plan", "s", CONVERSATION[:1]))
        model.complete(ModelRequest("plan", "s", CONVERSATION[:1], deadline=time.monotonic() + 10))
        with pytest.raises(ModelDeadline):
            model.complete(
                ModelRequest("plan", "s", CONVERSATION[:1], deadline=time.monotonic() + 1)
            )
    assert claude.sent[0]["timeout"] == TIMEOUT_S and 8 < claude.sent[1]["timeout"] <= 10
    timeouts = [sent["config"].http_options.timeout for sent in gemini.sent]
    assert timeouts[0] == TIMEOUT_S * 1000 and 8000 < timeouts[1] <= 10000
    assert len(claude.sent) == len(gemini.sent) == 2  # the late call was never sent


# -- what each provider sends ---------------------------------------------------------------------
CONVERSATION = (
    {"role": "user", "text": "Where is A-20417?"},
    {
        "role": "assistant",
        "text": "",
        "tool_calls": [{"id": "c1", "name": "get_order", "args": {"order_id": "A-20417"}}],
        "raw": None,
    },
    {"role": "tool", "call_id": "c1", "name": "get_order", "content": "<data>1</data>"},
)


def test_claude_gets_tool_results_in_one_user_message_and_the_tools_as_schemas() -> None:
    client = FakeAnthropic([claude_message({"type": "text", "text": "ok"})])
    tools = ({"name": "get_order", "description": "d", "parameters": {"type": "object"}},)
    AnthropicModel("claude-haiku-5-5", KEY, client=client).complete(
        ModelRequest("plan", "system", CONVERSATION, tools, 300)
    )
    sent = client.sent[0]
    assert sent["system"] == "system" and sent["max_tokens"] == 300
    assert sent["tools"] == [
        {"name": "get_order", "description": "d", "input_schema": {"type": "object"}}
    ]
    assert sent["messages"][1]["content"] == [
        {"type": "tool_use", "id": "c1", "name": "get_order", "input": {"order_id": "A-20417"}}
    ]
    assert sent["messages"][2] == {
        "role": "user",
        "content": [{"type": "tool_result", "tool_use_id": "c1", "content": "<data>1</data>"}],
    }


def test_two_tool_results_go_back_together() -> None:
    two = (
        *CONVERSATION,
        {"role": "tool", "call_id": "c2", "name": "search_kb", "content": "x"},
    )
    assert len(anthropic_messages(two)[2]["content"]) == 2
    assert len(gemini_contents(two)[2].parts) == 2


def test_gemini_gets_its_own_turn_back_with_the_thought_signature() -> None:
    client = gemini_script()
    model = GeminiModel("gemini-3.5-flash-lite", KEY, client=client)
    SupportAgent(model).start("Where is A-20417?", Toolbox(STORE, "C-1042"))
    last = client.sent[-1]
    model_turn = last["contents"][1]
    assert model_turn.role == "model" and model_turn.parts[0].thought_signature == b"sig"
    response = last["contents"][2].parts[0].function_response
    assert response.name == "get_order" and response.id is None  # Gemini sent no id
    assert response.response["result"].startswith('<data tool="get_order">')
    config = last["config"]
    assert config.automatic_function_calling.disable is True
    assert [f.name for f in config.tools[0].function_declarations] == [
        "search_kb",
        "get_order",
        "get_customer",
        "create_ticket",
        "issue_refund",
    ]


def test_gemini_usage_counts_thinking_as_output() -> None:
    turn = GeminiModel(
        "gemini-3.5-flash-lite", KEY, client=FakeGemini([gemini_response({"text": "hi"})])
    ).complete(ModelRequest("plan", "s", ({"role": "user", "text": "hi"},)))
    assert (turn.usage.input_tokens, turn.usage.output_tokens, turn.usage.thinking_tokens) == (
        100,
        10,
        5,
    )


def test_a_blocked_gemini_reply_is_empty_not_an_error() -> None:
    blocked = types.GenerateContentResponse.model_validate(
        {"prompt_feedback": {"block_reason": "SAFETY"}}
    )
    turn = GeminiModel("gemini-3.5-flash-lite", KEY, client=FakeGemini([blocked])).complete(
        ModelRequest("plan", "s", ({"role": "user", "text": "hi"},))
    )
    assert turn.text == "" and turn.stop_reason.startswith("blocked")


# -- failures -------------------------------------------------------------------------------------
REQUEST = httpx.Request("POST", "https://api.anthropic.com/v1/messages")


def claude_fails(error: Exception) -> Exception:
    model = AnthropicModel("claude-haiku-5-5", KEY, client=FakeAnthropic([error]))
    with pytest.raises(Exception) as raised:
        model.complete(ModelRequest("plan", "s", ({"role": "user", "text": "hi"},)))
    return raised.value


def test_claude_errors_become_model_errors_without_details() -> None:
    limited = claude_fails(
        anthropic.RateLimitError(
            "secret detail",
            response=httpx.Response(429, headers={"retry-after": "7"}, request=REQUEST),
            body=None,
        )
    )
    assert isinstance(limited, ModelRateLimited) and limited.retry_after_s == 7.0
    assert "secret detail" not in str(limited)
    assert isinstance(claude_fails(anthropic.APITimeoutError(request=REQUEST)), ModelUnavailable)
    server = anthropic.InternalServerError(
        "x", response=httpx.Response(500, request=REQUEST), body=None
    )
    assert isinstance(claude_fails(server), ModelUnavailable)
    bad_key = anthropic.AuthenticationError(
        "x", response=httpx.Response(401, request=REQUEST), body=None
    )
    refused = claude_fails(bad_key)
    assert isinstance(refused, ModelRefused) and str(refused) == "Claude API: HTTP 401"


def gemini_fails(error: Exception) -> Exception:
    model = GeminiModel("gemini-3.5-flash-lite", KEY, client=FakeGemini([error]))
    with pytest.raises(Exception) as raised:
        model.complete(ModelRequest("plan", "s", ({"role": "user", "text": "hi"},)))
    return raised.value


def test_a_gemini_429_names_the_quota_it_hit() -> None:
    body = {
        "error": {
            "code": 429,
            "message": "You exceeded your current quota",
            "status": "RESOURCE_EXHAUSTED",
            "details": [
                {
                    "@type": "type.googleapis.com/google.rpc.QuotaFailure",
                    "violations": [
                        {
                            "quotaMetric": "generate_content_free_tier_requests",
                            "quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier",
                            "quotaValue": "1000",
                        }
                    ],
                },
                {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "21s"},
            ],
        }
    }
    error = gemini_fails(errors.ClientError(429, body))
    assert isinstance(error, ModelRateLimited)
    assert error.quota_id == "GenerateRequestsPerDayPerProjectPerModel-FreeTier"
    assert (error.quota_value, error.retry_after_s) == ("1000", 21.0)


def test_other_gemini_failures() -> None:
    assert isinstance(gemini_fails(errors.ClientError(400, {"error": {}})), ModelRefused)
    assert isinstance(gemini_fails(errors.ServerError(503, {"error": {}})), ModelUnavailable)
    timeout = gemini_fails(httpx.ReadTimeout("slow"))
    assert isinstance(timeout, ModelUnavailable) and str(timeout) == "Gemini API: ReadTimeout"
    assert isinstance(gemini_fails(errors.ClientError(429, None)), ModelRateLimited)


def test_gemini_calls_without_ids_keep_their_own_result_after_an_approval() -> None:
    # Gemini sent no ids, in two turns. Matched by a per-turn id, the approval rewrote the
    # get_order result as the refund, and the model read R-3400 twice.
    client = FakeGemini(
        [
            gemini_response({"text": "refund"}),
            gemini_response(
                {"function_call": {"name": "get_order", "args": {"order_id": "A-20417"}}}
            ),
            gemini_response(
                {
                    "function_call": {
                        "name": "issue_refund",
                        "args": {"order_id": "A-20417", "amount": 480},
                    }
                }
            ),
            gemini_response({"text": "Refund R-3400 is issued."}),
        ]
    )
    tools = Toolbox(STORE, "C-1042")
    agent = SupportAgent(GeminiModel("gemini-3.5-flash-lite", KEY, client=client))
    run = agent.resume(agent.start("Refund A-20417.", tools), "approve", "support lead")
    assert run.reply == "Refund R-3400 is issued."
    results = [
        part.function_response
        for content in client.sent[-1]["contents"]
        for part in content.parts or []
        if part.function_response
    ]
    assert [r.name for r in results] == ["get_order", "issue_refund"]
    order, refund = (str(r.response["result"]) for r in results)
    assert '"order_id": "A-20417"' in order and "R-3400" not in order
    assert '"status": "issued"' in refund and "R-3400" in refund


def test_gemini_ids_made_up_here_are_unique_in_the_conversation() -> None:
    call = {"function_call": {"name": "get_order", "args": {}}}
    client = FakeGemini([gemini_response(call, call), gemini_response(call)])
    model = GeminiModel("gemini-3.5-flash-lite", KEY, client=client)
    first = model.complete(ModelRequest("plan", "s", CONVERSATION[:1]))
    second = model.complete(ModelRequest("plan", "s", (*CONVERSATION[:1], first.message())))
    ids = [c.id for c in (*first.tool_calls, *second.tool_calls)]
    assert len(set(ids)) == 3 and all(i.startswith("local-") for i in ids)


def test_gemini_never_goes_to_vertex_ai(monkeypatch: pytest.MonkeyPatch) -> None:
    # Vertex AI is billed; the variable alone would switch the client to it.
    monkeypatch.setenv("GOOGLE_GENAI_USE_VERTEXAI", "true")
    gemini = GeminiModel("gemini-3.5-flash-lite", KEY)
    assert gemini._client._api_client.vertexai is False
