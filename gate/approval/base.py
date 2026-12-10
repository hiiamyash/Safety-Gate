"""Check 4: human approval.

The Gate calls `await approver.request(req)` and gets True (approve) or False (deny).
No answer before the timeout counts as deny. The Telegram bot (partner task T3.2)
implements this same interface.
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Protocol

log = logging.getLogger("gate.approval")


@dataclass
class ApprovalRequest:
    client: str
    changes: dict[str, int]
    current: dict[str, int]
    prediction: str = ""


class Approver(Protocol):
    async def request(self, req: ApprovalRequest) -> bool: ...


class DenyApprover:
    """Default until a real approval channel exists: fail closed."""

    async def request(self, req: ApprovalRequest) -> bool:
        log.warning("approval needed for %s from %s - no approver configured, denying",
                    req.changes, req.client)
        return False


class StaticApprover:
    """For tests and demos: always returns the configured answer."""

    def __init__(self, answer: bool):
        self.answer = answer

    async def request(self, req: ApprovalRequest) -> bool:
        return self.answer


async def ask(approver: Approver, req: ApprovalRequest, timeout: float) -> bool:
    try:
        return bool(await asyncio.wait_for(approver.request(req), timeout))
    except TimeoutError:
        log.warning("approval timed out after %ss - denying", timeout)
        return False
