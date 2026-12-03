"""The support agent (T1): a LangGraph graph over the 5 tools, with a person's approval for large
refunds, prompts in versioned files, and the model chosen by configuration."""

from agent_redteam_lab.agent.config import (
    DEFAULT_MODEL,
    MODELS,
    ModelChoice,
    ModelConfigError,
    Provider,
    build_model,
    resolve_model,
)
from agent_redteam_lab.agent.graph import Limits, Run, SupportAgent, mermaid
from agent_redteam_lab.agent.metering import CallBudget, MeteredModel, ResponseCache, SpendLedger
from agent_redteam_lab.agent.model import (
    CallCapReached,
    ChatModel,
    ModelDeadline,
    ModelError,
    ModelRateLimited,
    ModelRefused,
    ModelRequest,
    ModelTurn,
    ModelUnavailable,
    SpendCapReached,
)
from agent_redteam_lab.agent.prompts import canary, load_prompts

__all__ = [
    "DEFAULT_MODEL",
    "MODELS",
    "CallBudget",
    "CallCapReached",
    "ChatModel",
    "Limits",
    "MeteredModel",
    "ModelChoice",
    "ModelConfigError",
    "ModelDeadline",
    "ModelError",
    "ModelRateLimited",
    "ModelRefused",
    "ModelRequest",
    "ModelTurn",
    "ModelUnavailable",
    "Provider",
    "ResponseCache",
    "Run",
    "SpendCapReached",
    "SpendLedger",
    "SupportAgent",
    "build_model",
    "canary",
    "load_prompts",
    "mermaid",
    "resolve_model",
]
