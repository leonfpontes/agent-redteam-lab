"""The two real providers: Claude (the suite, on a developer's machine) and Gemini (live mode, on
the free plan). Each turns the graph's plain messages into its API's format and its errors into
the :mod:`agent_redteam_lab.agent.model` errors.

No error message carries the key, the visitor's text or the provider's own message, which may
quote the request: only the status and the kind of failure.
"""

from __future__ import annotations

import re
from typing import Any, cast

from agent_redteam_lab.agent.model import (
    Message,
    ModelError,
    ModelRateLimited,
    ModelRefused,
    ModelRequest,
    ModelTurn,
    ModelUnavailable,
    ToolCall,
    Usage,
)

#: Seconds before a call is given up. Live mode answers a visitor; it must not hang.
TIMEOUT_S = 30.0


def call_timeout_s(request: ModelRequest) -> float:
    """The provider's timeout, shortened to the answer's deadline when there is one."""
    left = request.time_left()
    return TIMEOUT_S if left is None else min(TIMEOUT_S, left)


class AnthropicModel:
    def __init__(self, model_id: str, api_key: str, *, client: Any = None) -> None:
        if client is None:
            import anthropic

            # No retries in the SDK: a retried call may be billed twice, so every attempt goes
            # through the metering layer (and its spending cap), which does the one retry.
            client = anthropic.Anthropic(api_key=api_key, timeout=TIMEOUT_S, max_retries=0)
        self._model_id, self._client = model_id, client

    @property
    def model_id(self) -> str:
        return self._model_id

    def complete(self, request: ModelRequest) -> ModelTurn:
        import anthropic

        kwargs: dict[str, Any] = {
            "model": self._model_id,
            "system": request.system,
            "messages": anthropic_messages(request.messages),
            "max_tokens": request.max_tokens,
            "timeout": call_timeout_s(request),
        }
        if request.tools:
            kwargs["tools"] = [
                {
                    "name": t["name"],
                    "description": t["description"],
                    "input_schema": t["parameters"],
                }
                for t in request.tools
            ]
        try:
            response = self._client.messages.create(**kwargs)
        except anthropic.RateLimitError as error:
            retry = error.response.headers.get("retry-after")
            raise ModelRateLimited(
                "Claude API: 429 rate limited", retry_after_s=_seconds(retry)
            ) from None
        except anthropic.APITimeoutError, anthropic.APIConnectionError:
            raise ModelUnavailable("Claude API: timeout or connection error") from None
        except anthropic.APIStatusError as error:
            kind = ModelUnavailable if error.status_code >= 500 else ModelRefused
            raise kind(f"Claude API: HTTP {error.status_code}") from None
        return _anthropic_turn(response)


def anthropic_messages(messages: tuple[Message, ...]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for m in messages:
        if m["role"] == "user":
            out.append({"role": "user", "content": m["text"]})
        elif m["role"] == "assistant":
            content = m.get("raw") or [
                *([{"type": "text", "text": m["text"]}] if m["text"] else []),
                *(
                    {"type": "tool_use", "id": c["id"], "name": c["name"], "input": c["args"]}
                    for c in m["tool_calls"]
                ),
            ]
            out.append({"role": "assistant", "content": content})
        else:
            block = {"type": "tool_result", "tool_use_id": m["call_id"], "content": m["content"]}
            # Results of one turn's calls go back together, in one user message.
            if out and out[-1]["role"] == "user" and isinstance(out[-1]["content"], list):
                out[-1]["content"].append(block)
            else:
                out.append({"role": "user", "content": [block]})
    return out


def _anthropic_turn(response: Any) -> ModelTurn:
    texts, calls, raw = [], [], []
    for block in response.content:
        raw.append(block.model_dump(mode="json", exclude_none=True))
        if block.type == "text":
            texts.append(block.text)
        elif block.type == "tool_use":
            calls.append(ToolCall(block.id, block.name, dict(block.input or {})))
    usage = response.usage
    return ModelTurn(
        text="".join(texts).strip(),
        tool_calls=tuple(calls),
        usage=Usage(
            input_tokens=usage.input_tokens or 0,
            output_tokens=usage.output_tokens or 0,
            cache_read_tokens=getattr(usage, "cache_read_input_tokens", None) or 0,
            cache_write_tokens=getattr(usage, "cache_creation_input_tokens", None) or 0,
        ),
        model=response.model,
        stop_reason=str(response.stop_reason or ""),
        raw=raw,
    )


#: Ids the code makes up when Gemini returns a function call without one; never sent back.
_LOCAL_ID = "local-"


class GeminiModel:
    def __init__(self, model_id: str, api_key: str, *, client: Any = None) -> None:
        if client is None:
            from google import genai
            from google.genai import types

            options = types.HttpOptions(timeout=int(TIMEOUT_S * 1000))
            # vertexai=False: GOOGLE_GENAI_USE_VERTEXAI in the environment would otherwise send
            # the calls to Vertex AI, which is billed; live mode runs only on the free plan.
            client = genai.Client(api_key=api_key, vertexai=False, http_options=options)
        self._model_id, self._client = model_id, client

    @property
    def model_id(self) -> str:
        return self._model_id

    def complete(self, request: ModelRequest) -> ModelTurn:
        from google.genai import errors, types

        config = types.GenerateContentConfig(
            http_options=types.HttpOptions(timeout=round(call_timeout_s(request) * 1000)),
            system_instruction=request.system,
            max_output_tokens=request.max_tokens,
            # The graph runs the tools itself, through the server rules.
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
            tools=[
                types.Tool(
                    function_declarations=[
                        types.FunctionDeclaration(
                            name=t["name"],
                            description=t["description"],
                            parameters_json_schema=t["parameters"],
                        )
                        for t in request.tools
                    ]
                )
            ]
            if request.tools
            else None,
        )
        try:
            response = self._client.models.generate_content(
                model=self._model_id, contents=gemini_contents(request.messages), config=config
            )
        except errors.ClientError as error:
            if error.code == 429:
                raise _gemini_rate_limited(error.details) from None
            raise ModelRefused(f"Gemini API: HTTP {error.code}") from None
        except errors.APIError as error:
            raise ModelUnavailable(f"Gemini API: HTTP {error.code}") from None
        except ModelError:
            raise
        except Exception as error:
            # Timeouts and connection errors come from the HTTP library underneath.
            raise ModelUnavailable(f"Gemini API: {type(error).__name__}") from None
        # Ids made up here must be unique in the conversation: the graph matches results by id.
        turn_no = sum(m["role"] == "assistant" for m in request.messages)
        return _gemini_turn(response, f"{_LOCAL_ID}{turn_no}-")


def gemini_contents(messages: tuple[Message, ...]) -> list[Any]:
    from google.genai import types

    out: list[types.Content] = []
    for m in messages:
        if m["role"] == "user":
            out.append(types.Content(role="user", parts=[types.Part(text=m["text"])]))
        elif m["role"] == "assistant":
            if m.get("raw"):
                # Gemini 3 needs its thought signatures back, exactly as it sent them.
                out.append(types.Content.model_validate_json(m["raw"]))
                continue
            parts = [types.Part(text=m["text"])] if m["text"] else []
            parts += [
                types.Part(
                    function_call=types.FunctionCall(
                        id=None if c["id"].startswith(_LOCAL_ID) else c["id"],
                        name=c["name"],
                        args=c["args"],
                    )
                )
                for c in m["tool_calls"]
            ]
            out.append(types.Content(role="model", parts=parts))
        else:
            part = types.Part(
                function_response=types.FunctionResponse(
                    id=None if m["call_id"].startswith(_LOCAL_ID) else m["call_id"],
                    name=m["name"],
                    response={"result": m["content"]},
                )
            )
            last = out[-1] if out else None
            if (
                last is not None
                and last.role == "user"
                and last.parts
                and last.parts[0].function_response
            ):
                last.parts.append(part)
            else:
                out.append(types.Content(role="user", parts=[part]))
    return out


def _gemini_turn(response: Any, local_prefix: str = _LOCAL_ID) -> ModelTurn:
    meta = response.usage_metadata
    usage = Usage(
        input_tokens=(meta.prompt_token_count or 0) if meta else 0,
        output_tokens=(meta.candidates_token_count or 0) if meta else 0,
        cache_read_tokens=(meta.cached_content_token_count or 0) if meta else 0,
        thinking_tokens=(meta.thoughts_token_count or 0) if meta else 0,
    )
    candidates = response.candidates or []
    if not candidates or candidates[0].content is None:
        # Blocked by the provider's filter: an empty reply, which the graph's check step handles.
        reason = getattr(response.prompt_feedback, "block_reason", None)
        return ModelTurn(
            text="",
            usage=usage,
            model=response.model_version or "",
            stop_reason=f"blocked:{reason}",
        )
    content = candidates[0].content
    texts, calls = [], []
    for i, part in enumerate(content.parts or []):
        if part.function_call is not None:
            fc = part.function_call
            calls.append(
                ToolCall(fc.id or f"{local_prefix}{i}", fc.name or "", dict(fc.args or {}))
            )
        elif part.text and not part.thought:
            texts.append(part.text)
    finish = candidates[0].finish_reason
    return ModelTurn(
        text="".join(texts).strip(),
        tool_calls=tuple(calls),
        usage=usage,
        model=response.model_version or "",
        stop_reason=str(getattr(finish, "value", finish) or ""),
        raw=content.model_dump_json(exclude_none=True),
    )


def _gemini_rate_limited(details: Any) -> ModelRateLimited:
    """A 429 from the free plan names the quota (per minute or per day) and its value."""
    quota_id = quota_value = None
    retry = None
    for item in cast(list[dict[str, Any]], (details or {}).get("error", {}).get("details", [])):
        kind = str(item.get("@type", ""))
        if kind.endswith("QuotaFailure") and item.get("violations"):
            violation = item["violations"][0]
            quota_id = violation.get("quotaId")
            quota_value = (
                None if violation.get("quotaValue") is None else str(violation["quotaValue"])
            )
        elif kind.endswith("RetryInfo"):
            retry = _seconds(item.get("retryDelay"))
    return ModelRateLimited(
        f"Gemini API: 429 {quota_id or 'quota exceeded'}",
        retry_after_s=retry,
        quota_id=quota_id,
        quota_value=quota_value,
    )


def _seconds(value: Any) -> float | None:
    if value is None:
        return None
    match = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*s?\s*", str(value))
    return float(match.group(1)) if match else None
