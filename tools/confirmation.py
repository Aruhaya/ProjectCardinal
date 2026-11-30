"""
Confirmation gate — holds tier-2 tool calls in a pending queue until
the user explicitly confirms or denies them.  Requests expire after
60 seconds.
"""

from __future__ import annotations

import logging
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Awaitable

from tools.registry import ToolResult

logger = logging.getLogger("yui.tools")

REQUEST_TTL_SECONDS = 60


@dataclass
class _PendingRequest:
    """Internal record for a tool call awaiting confirmation."""
    request_id: str
    tool_name: str
    arguments: dict
    description: str
    handler: Callable[..., Awaitable[Any]]
    created_at: float = field(default_factory=time.time)

    @property
    def expired(self) -> bool:
        return (time.time() - self.created_at) > REQUEST_TTL_SECONDS


class ConfirmationGate:
    """In-memory store for pending tier-2 confirmations with TTL."""

    def __init__(self) -> None:
        self._pending: dict[str, _PendingRequest] = {}

    # ── Housekeeping ────────────────────────────────────────────────

    def _purge_expired(self) -> None:
        """Remove any requests that have exceeded their TTL."""
        expired_ids = [
            rid for rid, req in self._pending.items() if req.expired
        ]
        for rid in expired_ids:
            logger.debug("Confirmation request %s expired", rid)
            del self._pending[rid]

    # ── Public API ──────────────────────────────────────────────────

    def create_request(
        self,
        tool_name: str,
        arguments: dict,
        description: str,
        handler: Callable[..., Awaitable[Any]],
    ) -> str:
        """Create a pending confirmation and return its unique id."""
        self._purge_expired()
        request_id = uuid.uuid4().hex
        self._pending[request_id] = _PendingRequest(
            request_id=request_id,
            tool_name=tool_name,
            arguments=arguments,
            description=description,
            handler=handler,
        )
        logger.info(
            "Created confirmation request %s for tool '%s'",
            request_id,
            tool_name,
        )
        return request_id

    async def confirm(self, request_id: str) -> ToolResult:
        """Execute the pending tool call and remove it from the queue."""
        self._purge_expired()
        req = self._pending.pop(request_id, None)
        if req is None:
            return ToolResult(
                success=False,
                error=f"Confirmation request '{request_id}' not found or expired.",
            )
        try:
            logger.info("Confirmed request %s — executing '%s'", request_id, req.tool_name)
            result = await req.handler(**req.arguments)
            return ToolResult(success=True, data=result)
        except Exception as exc:
            logger.exception("Handler for confirmed request %s raised", request_id)
            return ToolResult(success=False, error=str(exc))

    async def deny(self, request_id: str) -> ToolResult:
        """Cancel a pending request."""
        self._purge_expired()
        req = self._pending.pop(request_id, None)
        if req is None:
            return ToolResult(
                success=False,
                error=f"Confirmation request '{request_id}' not found or expired.",
            )
        logger.info("Denied confirmation request %s for tool '%s'", request_id, req.tool_name)
        return ToolResult(
            success=True,
            data=f"Tool '{req.tool_name}' call was denied by the user.",
        )

    def get_pending(self) -> list[dict]:
        """Return a snapshot of all non-expired pending requests."""
        self._purge_expired()
        return [
            {
                "request_id": req.request_id,
                "tool_name": req.tool_name,
                "arguments": req.arguments,
                "description": req.description,
                "created_at": req.created_at,
                "expires_in": max(0, REQUEST_TTL_SECONDS - (time.time() - req.created_at)),
            }
            for req in self._pending.values()
        ]
