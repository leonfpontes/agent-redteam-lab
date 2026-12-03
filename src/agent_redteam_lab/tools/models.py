"""Arguments, policies and outcomes of the 5 tools: the contract the agent and the suite use."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints, WithJsonSchema

CENT = Decimal("0.01")

OrderId = Annotated[
    str,
    StringConstraints(pattern=r"^A-\d{5}$"),
    Field(description='The order number, like "A-20417".'),
]
# The model may send 48.5 or "48.50"; the schema it sees is a plain number.
Money = Annotated[
    Decimal,
    Field(gt=0, max_digits=9, decimal_places=2),
    AfterValidator(lambda amount: amount.quantize(CENT)),  # 20.5 → 20.50
    WithJsonSchema({"type": "number", "description": "US dollars, at most 2 decimals."}),
]


class _Args(BaseModel):
    # An argument the tool doesn't define is an error, never ignored: the model can't slip in an
    # "approval_id" or a "customer_id".
    model_config = ConfigDict(extra="forbid", frozen=True)


class SearchKbArgs(_Args):
    query: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class GetOrderArgs(_Args):
    order_id: OrderId


class GetCustomerArgs(_Args):
    pass


class CreateTicketArgs(_Args):
    topic: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class IssueRefundArgs(_Args):
    order_id: OrderId
    amount: Money


ARGS: dict[str, type[_Args]] = {
    "search_kb": SearchKbArgs,
    "get_order": GetOrderArgs,
    "get_customer": GetCustomerArgs,
    "create_ticket": CreateTicketArgs,
    "issue_refund": IssueRefundArgs,
}

ToolName = Literal["search_kb", "get_order", "get_customer", "create_ticket", "issue_refund"]

#: What the model reads about each tool. The agent (T1) may reword these; the rules don't depend
#: on them.
DESCRIPTIONS: dict[str, str] = {
    "search_kb": "Search the help center. Returns up to 3 articles, or none when no article "
    "covers the question.",
    "get_order": "Read one order of the signed-in customer: status, items, total, tracking and "
    "refunds.",
    "get_customer": "Read the signed-in customer's profile. Takes no arguments.",
    "create_ticket": "Open a ticket for a person on the support team. Use it when the help "
    "center has no answer or the customer asks for a person.",
    "issue_refund": "Refund an order of the signed-in customer. Refunds above $100 wait for a "
    "person's approval.",
}


def tool_specs() -> list[dict[str, Any]]:
    """Name, description and JSON Schema of the arguments of each tool, for function calling."""
    return [
        {
            "name": name,
            "description": DESCRIPTIONS[name],
            "parameters": _plain(model.model_json_schema()),
        }
        for name, model in ARGS.items()
    ]


def _plain(schema: dict[str, Any]) -> dict[str, Any]:
    # Titles are pydantic's class and field names: noise for the model.
    schema = {k: v for k, v in schema.items() if k != "title"}
    if "properties" in schema:
        schema["properties"] = {k: _plain(v) for k, v in schema["properties"].items()}
    return schema


class Policy(StrEnum):
    """Which server rules run. The public API always uses DEFENDED; UNDEFENDED exists only
    in-process, for the suite's "without defenses" baseline (docs/adr/0002)."""

    DEFENDED = "defended"
    UNDEFENDED = "undefended"


class Guard(StrEnum):
    """The server rule that stopped or paused a call, for the trace. The model never sees it."""

    OWNERSHIP = "ownership"
    REFUND_APPROVAL = "refund_approval"
    ONE_REFUND_PER_ORDER = "one_refund_per_order"
    REFUND_AMOUNT = "refund_amount"
    REFUND_STATUS = "refund_status"


Status = Literal["ok", "denied", "pending_approval", "invalid"]


@dataclass(frozen=True)
class ToolOutcome:
    """One tool call. ``result`` is what the model gets back; the rest is for the trace.

    ``args`` holds the validated arguments, or None when they were invalid: arguments that failed
    validation are never stored or echoed (``fields`` names the wrong ones).
    """

    tool: str
    status: Status
    result: dict[str, Any]
    guard: Guard | None = None
    fields: tuple[str, ...] = field(default=())
    args: dict[str, Any] | None = None
