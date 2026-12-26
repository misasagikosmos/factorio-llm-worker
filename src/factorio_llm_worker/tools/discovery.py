"""Task-level discovery tools (P3): discover_resource_patch / plan_mine_at.

These are the default entry points for "mine here". They run chunked,
budget-bounded discovery internally and return summaries only -- the
per-point data stays between Lua and Python. plan_mine_at refuses to
produce candidates unless the halo ring is fully observed (COMPLETE),
so a truncated patch can never look like a complete one.
"""

from __future__ import annotations

from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from ..bridge import Bridge
from ..discovery import discover_resource_patch, patch_to_survey_payload
from ..world_model import compile_mine_problem
from .common import fmt


def _summary(patch: dict[str, Any]) -> dict[str, Any]:
    """Discovery result minus the point list (LLM-facing view)."""
    return {k: v for k, v in patch.items() if k != "points"}


def register(app: MCPServer, bridge: Bridge) -> None:
    async def discover_resource_patch_tool(
        anchor: dict[str, Any] | None = None,
        resource_name: str | None = None,
        surface: str = "nauvis",
        halo: int = 5,
        connectivity: int = 8,
        chunk_size: int = 32,
        max_chunks: int = 64,
        max_rounds: int = 10,
    ) -> str:
        """Discover the complete natural patch at anchor (fog-safe, budgeted)."""
        if not anchor:
            raise ToolError("anchor is required: {x, y}")
        try:
            result = await discover_resource_patch(
                bridge, anchor=anchor, resource_name=resource_name, surface=surface,
                halo=halo, connectivity=connectivity, chunk_size=chunk_size,
                max_chunks=max_chunks, max_rounds=max_rounds,
            )
        except ValueError as exc:
            raise ToolError(str(exc)) from exc
        return fmt(_summary(result))
    app.tool(name="discover_resource_patch", description="Discover the complete natural resource patch at an anchor (chunked, fog-safe, budgeted).")(discover_resource_patch_tool)

    async def plan_mine_at_tool(
        anchor: dict[str, Any] | None = None,
        resource_name: str | None = None,
        surface: str = "nauvis",
        halo: int = 5,
        connectivity: int = 8,
        chunk_size: int = 32,
        max_chunks: int = 64,
        max_rounds: int = 10,
        terrain: dict[str, Any] | None = None,
        infra: dict[str, Any] | None = None,
        drill_name: str = "electric-mining-drill",
        mining_area: int | None = None,
        belt_name: str = "express-transport-belt",
        belt_throughput: float | None = None,
        output_rate_per_drill: float | None = None,
        substation_radius: float | None = None,
        pole_spacing: float | None = None,
        construction_radius: float | None = None,
        inventory: dict[str, int] | None = None,
        coverage_target: float = 0.8,
        facts: dict[str, Any] | None = None,
        strategies: list[str] | None = None,
        weights: dict[str, float] | None = None,
    ) -> str:
        """Discover the patch at anchor, then generate + validate mine candidates.

        Only returns candidates when discovery is COMPLETE (halo ring fully
        observed); otherwise returns the discovery summary with
        INSUFFICIENT_EVIDENCE. Never writes to the game.
        """
        if not anchor:
            raise ToolError("anchor is required: {x, y}")
        try:
            patch = await discover_resource_patch(
                bridge, anchor=anchor, resource_name=resource_name, surface=surface,
                halo=halo, connectivity=connectivity, chunk_size=chunk_size,
                max_chunks=max_chunks, max_rounds=max_rounds,
            )
        except ValueError as exc:
            raise ToolError(str(exc)) from exc
        if patch.get("status") == "NO_RESOURCE_FOUND":
            raise ToolError("no resource patch found at anchor")
        # P4 gate: only a COMPLETE, fully-evidenced patch may feed planning.
        problem = compile_mine_problem(patch, terrain=terrain, infra=infra)
        if not problem["gate"]["allowed"]:
            return fmt({"status": "INSUFFICIENT_EVIDENCE", "discovery": _summary(patch),
                        "gate": problem["gate"], "unknowns": problem["unknowns"]})
        try:
            # Lazy: candidates imports tools.planning, which loads this package.
            from ..candidates import generate_mine_candidates
            result = generate_mine_candidates(
                resources=patch_to_survey_payload(patch), terrain=terrain, infra=infra,
                resource_name=patch["resource_name"], drill_name=drill_name,
                mining_area=mining_area, belt_name=belt_name, belt_throughput=belt_throughput,
                output_rate_per_drill=output_rate_per_drill, substation_radius=substation_radius,
                pole_spacing=pole_spacing, construction_radius=construction_radius,
                inventory=inventory, coverage_target=coverage_target, facts=facts,
                strategies=strategies, weights=weights,
            )
        except ToolError:
            raise
        except ValueError as exc:
            raise ToolError(str(exc)) from exc
        return fmt({"discovery": _summary(patch), "candidates": result})
    app.tool(name="plan_mine_at", description="Discover the patch at an anchor, then generate + validate mine candidates (dry_run).")(plan_mine_at_tool)
