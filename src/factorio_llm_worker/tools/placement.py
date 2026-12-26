"""Placement tools: place_ghost_checked / build_plan_ghosts (ghost-only, idempotent)."""

from __future__ import annotations

from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from ..bridge import Bridge
from .common import fmt, gated_call


def register(app: MCPServer, bridge: Bridge) -> None:
    async def place_ghost_checked(surface: str = "nauvis", item: dict[str, Any] | None = None, dry_run: bool = True) -> str:
        """Pre-check and place one ghost: can_place double-check, then read-back verification."""
        if not item or not item.get("name") or not item.get("position"):
            raise ToolError("item is required: {name, position: {x, y}, direction?}")
        return fmt(await gated_call(bridge, "place_ghost_checked", {"surface": surface, "item": item, "dry_run": dry_run}))
    app.tool(name="place_ghost_checked", description="Pre-check and place one ghost (dry_run by default).")(place_ghost_checked)

    async def build_plan_ghosts(surface: str = "nauvis", items: list[dict[str, Any]] | None = None, dry_run: bool = True) -> str:
        """Preview or apply a list of ghost placements, idempotently, with per-item evidence."""
        if not items:
            raise ToolError("items is required")
        return fmt(await gated_call(bridge, "build_plan_ghosts", {"surface": surface, "items": items, "dry_run": dry_run}))
    app.tool(name="build_plan_ghosts", description="Preview/apply a ghost plan, idempotently (dry_run by default).")(build_plan_ghosts)

