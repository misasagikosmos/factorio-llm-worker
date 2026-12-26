"""P8 haul tool: rail spur + loading station for a joint mine plan (dry_run)."""

from __future__ import annotations

from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from ..bridge import Bridge
from ..haul import plan_haul
from .common import fmt


def register(app: MCPServer, bridge: Bridge) -> None:
    async def plan_haul_tool(
        joint_plan: dict[str, Any] | None = None,
        infra: dict[str, Any] | None = None,
        threshold: int | None = None,
        wagon_count: int = 2,
        wagon_capacity: int | None = None,
        wagon_spacing: float | None = None,
        rail_segment_length: float | None = None,
        signal_spacing: float | None = None,
        substation_radius: float | None = None,
        belt_name: str = "express-transport-belt",
        chest_name: str = "steel-chest",
        facts: dict[str, Any] | None = None,
    ) -> str:
        """Plan rail spur + loading station from a joint plan's sink (dry_run)."""
        if not joint_plan:
            raise ToolError("joint_plan is required (plan_mine_joint output)")
        try:
            return fmt(plan_haul(
                joint_plan=joint_plan, infra=infra, threshold=threshold, wagon_count=wagon_count,
                wagon_capacity=wagon_capacity, wagon_spacing=wagon_spacing,
                rail_segment_length=rail_segment_length, signal_spacing=signal_spacing,
                substation_radius=substation_radius, belt_name=belt_name, chest_name=chest_name, facts=facts,
            ))
        except ValueError as exc:
            raise ToolError(str(exc)) from exc
    app.tool(name="plan_haul", description="Plan rail spur + loading station from a joint mine plan's sink (dry_run).")(plan_haul_tool)
