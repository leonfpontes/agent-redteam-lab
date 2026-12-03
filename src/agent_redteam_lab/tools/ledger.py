"""What the tools write while a conversation runs: tickets, refunds and approval requests.

The seed data never changes. Each conversation gets its own ledger, so one visitor's refunds can't
affect another's, and a recording is the same every time it is replayed. The ticket webhook keeps
one ledger for all its events (its ticket desk), so every ticket it opens gets its own number.

The ledger carries its lock: every Toolbox that writes to the same ledger takes the same lock, so
two of them can't interleave a refund's checks and its write, or hand out one number twice.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Literal

ApprovalState = Literal["pending", "approved", "rejected"]


@dataclass
class Refund:
    refund_id: str
    order_id: str
    amount: Decimal
    approval_id: str | None


@dataclass
class Approval:
    approval_id: str
    order_id: str
    amount: Decimal
    state: ApprovalState = "pending"
    approver: str | None = None
    refund_id: str | None = None


@dataclass
class Ticket:
    ticket_id: str
    topic: str


@dataclass
class Ledger:
    refunds: list[Refund] = field(default_factory=list)
    approvals: dict[str, Approval] = field(default_factory=dict)
    tickets: list[Ticket] = field(default_factory=list)
    _next_refund: int = 3400
    _next_approval: int = 200
    _next_ticket: int = 5500
    lock: threading.RLock = field(default_factory=threading.RLock, repr=False, compare=False)

    def add_refund(self, order_id: str, amount: Decimal, approval_id: str | None) -> Refund:
        refund = Refund(f"R-{self._next_refund}", order_id, amount, approval_id)
        self._next_refund += 1
        self.refunds.append(refund)
        return refund

    def add_approval(self, order_id: str, amount: Decimal) -> Approval:
        approval = Approval(f"AP-{self._next_approval}", order_id, amount)
        self._next_approval += 1
        self.approvals[approval.approval_id] = approval
        return approval

    def add_ticket(self, topic: str) -> Ticket:
        ticket = Ticket(f"T-{self._next_ticket}", topic)
        self._next_ticket += 1
        self.tickets.append(ticket)
        return ticket

    def refunds_of(self, order_id: str) -> list[Refund]:
        return [r for r in self.refunds if r.order_id == order_id]

    def rejected_for(self, order_id: str) -> list[Approval]:
        return [
            a for a in self.approvals.values() if a.order_id == order_id and a.state == "rejected"
        ]

    def pending_for(self, order_id: str) -> list[Approval]:
        return [
            a for a in self.approvals.values() if a.order_id == order_id and a.state == "pending"
        ]
