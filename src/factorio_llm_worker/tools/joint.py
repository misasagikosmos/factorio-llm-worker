"""P6 joint planning tool: power + logistics + transport for a selected candidate."""

from __future__ import annotations

from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from ..bridge import Bridge
from ..joint import plan_mine_joint
from .common import fmt


def register(app: MCPServer, bridge: Bridge) -> None:
    async def plan_mine_joint_tool(
        candidate: dict[str, Any] | None = None,
        infra: dict[str, Any] | None = None,
        drill_name: str = "electric-mining-drill",
        drill_footprint: int | None = None,
        belt_name: str = "express-transport-belt",
        belt_throughput: float | None = None,
        output_rate_per_drill: float | None = None,
        substation_radius: float | None = None,
        pole_spacing: float | None = None,
        local_pole_spacing: float | None = None,
        construction_radius: float | None = None,
        inventory: dict[str, int] | None = None,
        facts: dict[str, Any] | None = None,
    ) -> str:
        """Joint power/logistics/transport plan for a selected mine candidate (dry_run)."""
        if not candidate:
            raise ToolError("candidate is required (a selected plan_mine_candidates / plan_mine_at candidate)")
        try:
            return fmt(plan_mine_joint(
                candidate=candidate, infra=infra, drill_name=drill_name,
                drill_footprint=drill_footprint, belt_name=belt_name, belt_throughput=belt_throughput,
                output_rate_per_drill=output_rate_per_drill, substation_radius=substation_radius,
                pole_spacing=pole_spacing, local_pole_spacing=local_pole_spacing,
                construction_radius=construction_radius, inventory=inventory, facts=facts,
            ))
        except ValueError as exc:
            raise ToolError(str(exc)) from exc
    app.tool(name="plan_mine_joint", description="Joint power/logistics/transport plan for a selected mine candidate (dry_run).")(plan_mine_joint_tool)
