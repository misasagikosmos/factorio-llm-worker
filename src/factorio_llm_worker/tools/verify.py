"""P7 post-build verification tool: inspect a built mine and compare with its plan."""

from __future__ import annotations

from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from ..bridge import Bridge
from ..verify import verify_build
from .common import fmt, gated_call


def register(app: MCPServer, bridge: Bridge) -> None:
    async def verify_mine_build(
        candidate: dict[str, Any] | None = None,
        joint_plan: dict[str, Any] | None = None,
        area: dict[str, Any] | None = None,
        surface: str = "nauvis",
        limit: int = 500,
    ) -> str:
        """Verify a built mine against its candidate + joint plan (read-only)."""
        if not candidate:
            raise ToolError("candidate is required (a selected plan_mine_candidates / plan_mine_at candidate)")
        if not area:
            raise ToolError("area is required: {left_top: {x, y}, right_bottom: {x, y}}")
        observed = await gated_call(bridge, "inspect_build", {"surface": surface, "area": area, "limit": limit})
        try:
            return fmt(verify_build(candidate=candidate, joint_plan=joint_plan, observed=observed))
        except ValueError as exc:
            raise ToolError(str(exc)) from exc
    app.tool(name="verify_mine_build", description="Verify a built mine against its plan: Expected vs Actual with root-cause attribution (read-only).")(verify_mine_build)
