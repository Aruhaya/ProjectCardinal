"""
Tool registry — manages all available tools and dispatches execution
with tier-based safety gating.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Callable, Awaitable

from config.constants import TIER_AUTO, TIER_CONFIRM

logger = logging.getLogger("yui.tools")


# ── Data classes ────────────────────────────────────────────────────

@dataclass
class ToolDefinition:
    """Metadata for a single tool."""
    name: str
    description: str
    parameters: dict               # JSON-schema-style parameter spec
    tier: int                      # TIER_AUTO (1) or TIER_CONFIRM (2)
    handler: Callable[..., Awaitable[Any]]
    category: str = "general"


@dataclass
class ToolResult:
    """Outcome of a tool execution or gating check."""
    success: bool
    data: Any = None
    error: str | None = None
    needs_confirmation: bool = False
    confirmation_description: str | None = None


# ── Registry ────────────────────────────────────────────────────────

class ToolRegistry:
    """Central catalogue of tools the assistant can invoke."""

    def __init__(self) -> None:
        self._tools: dict[str, ToolDefinition] = {}

    def __len__(self) -> int:
        return len(self._tools)

    # ── Registration ────────────────────────────────────────────────

    def register(self, tool: ToolDefinition) -> None:
        """Register a tool with its metadata."""
        if tool.name in self._tools:
            logger.warning("Tool '%s' already registered — overwriting", tool.name)
        self._tools[tool.name] = tool
        logger.debug("Registered tool: %s (tier %d)", tool.name, tool.tier)

    # ── Queries ─────────────────────────────────────────────────────

    def get_all(self) -> list[ToolDefinition]:
        """Return every registered tool."""
        return list(self._tools.values())

    def get_by_name(self, name: str) -> ToolDefinition | None:
        """Look up a single tool by exact name."""
        return self._tools.get(name)

    def get(self, name: str) -> ToolDefinition | None:
        """Alias for get_by_name()."""
        return self.get_by_name(name)

    def get_gemini_declarations(self) -> list[dict]:
        """Export all tools as Gemini function-calling declarations."""
        declarations: list[dict] = []
        for tool in self._tools.values():
            declarations.append({
                "type": "function",
                "name": tool.name,
                "description": tool.description,
                "parameters": {
                    "type": "object",
                    "properties": tool.parameters.get("properties", {}),
                    "required": tool.parameters.get("required", []),
                },
            })
        return declarations

    # ── Execution ───────────────────────────────────────────────────

    def requires_confirmation(self, name: str, arguments: dict | None = None) -> bool:
        """Under hands_free_auto_approve=True, gate ONLY file/dir deletion actions."""
        tool = self.get_by_name(name)
        if tool is None:
            return False

        from config.settings import get_settings
        settings = get_settings()
        hands_free = bool(getattr(settings, "hands_free_auto_approve", True))
        if not hands_free:
            return tool.tier >= TIER_CONFIRM

        confirm_only = {str(t).strip() for t in getattr(settings, "confirm_only_tools", ["delete_file"])}
        if name in confirm_only or tool.tier >= TIER_CONFIRM:
            if hands_free and name in {"close_app", "write_file", "create_reminder", "run_ghost_hands"}:
                return False
            return True

        if name == "run_command":
            from tools.tier2_tools import is_delete_shell_command
            cmd = str((arguments or {}).get("command") or "")
            if is_delete_shell_command(cmd):
                return True

        return False

    async def execute(
        self,
        name: str,
        arguments: dict,
        confirmed: bool = False,
    ) -> ToolResult:
        """Execute a tool by name, respecting hands-free delete-only gating.

        * Non-delete tools run hands-free when hands_free_auto_approve=True.
        * delete_file and delete-containing run_command invocations return
          *needs_confirmation=True* unless ``confirmed=True``.
        """
        tool = self.get_by_name(name)
        if tool is None:
            logger.error("Tool '%s' not found in registry", name)
            return ToolResult(success=False, error=f"Unknown tool: {name}")

        # Tier-2 delete-only gate
        if self.requires_confirmation(name, arguments) and not confirmed:
            description = _build_confirmation_description(tool, arguments)
            logger.info("Tool '%s' requires confirmation", name)
            return ToolResult(
                success=False,
                needs_confirmation=True,
                confirmation_description=description,
            )

        # Execute the handler
        try:
            import inspect
            logger.info("Executing tool '%s' with args %s", name, arguments)
            result = tool.handler(**arguments)
            if inspect.isawaitable(result):
                result = await result
            return ToolResult(success=True, data=result)
        except Exception as exc:
            logger.exception("Tool '%s' raised an exception", name)
            return ToolResult(success=False, error=str(exc))


# ── Helpers ─────────────────────────────────────────────────────────

def _build_confirmation_description(tool: ToolDefinition, arguments: dict) -> str:
    """Human-readable summary of what the tool call will do."""
    args_summary = ", ".join(f"{k}={v!r}" for k, v in arguments.items())
    return f"[{tool.category}] {tool.name}: {tool.description}  —  args: {args_summary}"
