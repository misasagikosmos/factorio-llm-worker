"""Rail tools (Phase 4): rail_extend_greedy (endpoint greedy, ghost-only)."""

from __future__ import annotations

import asyncio

from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from ..bridge import Bridge
from .common import fmt, gated_call


def register(app: MCPServer, bridge: Bridge) -> None:
    async def rail_extend_greedy(
        surface: str = "nauvis",
        from_: dict[str, Any] | None = None,
        end_index: int | None = None,
        choose: int | None = None,
        dry_run: bool = True,
    ) -> str:
        """Greedy rail extension from a rail end (game-side geometry). One ghost per apply call."""
        if not from_ or not from_.get("position"):
            raise ToolError("from is required: {position: {x, y}}")
        params: dict[str, Any] = {"surface": surface, "from": from_, "dry_run": dry_run}
        if end_index is not None: params["end_index"] = end_index
        if choose is not None: params["choose"] = choose
        return fmt(await gated_call(bridge, "rail_extend_greedy", params))
    app.tool(name="rail_extend_greedy", description="Greedy rail extension from a rail end (dry_run by default; one ghost per apply).")(rail_extend_greedy)

    async def rail_extend_chain(
        surface: str = "nauvis",
        from_: dict[str, Any] | None = None,
        end_index: int | None = None,
        choose: int | None = None,
        max_steps: int = 3,
        build_timeout_s: float = 60.0,
        poll_interval_s: float = 1.0,
    ) -> str:
        """Chain driver: place one ghost, poll until robots build it, continue from the new end.

        Ghosts have no rail ends (probed), so the loop waits for the built entity
        instead of guessing geometry. Stops on ambiguity (no candidates / blocked /
        build timeout) and returns what was placed.
        """
        if not from_ or not from_.get("position"):
            raise ToolError("from is required: {position: {x, y}}")
        if max_steps < 1:
            raise ToolError("max_steps must be >= 1")
        steps: list[dict[str, Any]] = []
        current_from = from_
        stopped_reason = "max_steps"
        for _ in range(max_steps):
            preview = await gated_call(bridge, "rail_extend_greedy", {"surface": surface, "from": current_from, "end_index": end_index, "dry_run": True})
            if not preview.get("candidates"):
                stopped_reason = "no_candidates"
                break
            apply_params: dict[str, Any] = {"surface": surface, "from": current_from, "end_index": end_index, "dry_run": False}
            if choose is not None: apply_params["choose"] = choose
            placed = await gated_call(bridge, "rail_extend_greedy", apply_params)
            steps.append(placed)
            if placed.get("status") != "placed":
                stopped_reason = placed.get("status") or "failed"
                break
            # Poll until the ghost is built: a dry_run from the placed position
            # only succeeds once a real rail entity exists there.
            deadline = asyncio.get_running_loop().time() + build_timeout_s
            built = False
            while asyncio.get_running_loop().time() < deadline:
                try:
                    await gated_call(bridge, "rail_extend_greedy", {"surface": surface, "from": {"position": placed["placed_position"]}, "dry_run": True})
                    built = True
                    break
                except Exception:
                    await asyncio.sleep(poll_interval_s)
            if not built:
                stopped_reason = "build_timeout"
                break
            # Next segment: drop the original end_index; the free end of the
            # newly built segment may be the other side.
            end_index = None
            current_from = {"position": placed["placed_position"]}
        return fmt({"dry_run": False, "steps": steps, "completed_steps": len(steps), "stopped_reason": stopped_reason})
    app.tool(name="rail_extend_chain", description="Chain driver for greedy rail extension (waits for robot builds between steps).")(rail_extend_chain)
