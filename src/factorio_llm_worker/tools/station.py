"""Station tools (Phase 4): configure_station_chain, wire_connect, set_trains_limit, set_constant_combinator."""

from __future__ import annotations

from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from ..bridge import Bridge
from .common import fmt, gated_call


def register(app: MCPServer, bridge: Bridge) -> None:
    async def configure_station_chain(
        surface: str = "nauvis",
        c2_position: dict[str, Any] | None = None,
        c1_position: dict[str, Any] | None = None,
        stop_position: dict[str, Any] | None = None,
        stop_name: str | None = None,
        ore: str = "iron-ore",
        threshold: int = 960,
        chests: list[dict[str, Any]] | None = None,
        wire: bool = True,
        dry_run: bool = True,
    ) -> str:
        """Configure chest->C2->C1->stop signal chain (whole-table parameters, red only)."""
        if not c2_position or not c1_position or not stop_position:
            raise ToolError("c2_position, c1_position and stop_position are required")
        if not isinstance(threshold, int) or threshold <= 0:
            raise ToolError("threshold must be a positive integer")
        params: dict[str, Any] = {
            "surface": surface, "c2_position": c2_position, "c1_position": c1_position,
            "stop_position": stop_position, "ore": ore, "threshold": threshold, "wire": wire, "dry_run": dry_run,
        }
        if stop_name: params["stop_name"] = stop_name
        if chests: params["chests"] = chests
        return fmt(await gated_call(bridge, "configure_station_chain", params))
    app.tool(name="configure_station_chain", description="Configure a station signal chain (dry_run by default).")(configure_station_chain)

    async def wire_connect(
        surface: str = "nauvis",
        from_: dict[str, Any] | None = None,
        to: dict[str, Any] | None = None,
        dry_run: bool = True,
    ) -> str:
        """Connect two wire connectors (dot-call connect_to, verified by is_connected_to)."""
        if not from_ or not to or not from_.get("position") or not to.get("position"):
            raise ToolError("from and to are required: {position: {x, y}, connector_id?, name?}")
        return fmt(await gated_call(bridge, "wire_connect", {"surface": surface, "from": from_, "to": to, "dry_run": dry_run}))
    app.tool(name="wire_connect", description="Connect two wire connectors (dry_run by default).")(wire_connect)

    async def set_trains_limit(
        surface: str = "nauvis",
        stop_position: dict[str, Any] | None = None,
        stop_name: str | None = None,
        limit: int | None = None,
        dry_run: bool = True,
    ) -> str:
        """Set a train-stop's numeric trains_limit (entity property, nil = no limit)."""
        if not stop_position:
            raise ToolError("stop_position is required")
        if limit is not None and limit <= 0:
            raise ToolError("limit must be positive (omit for no limit)")
        params: dict[str, Any] = {"surface": surface, "stop_position": stop_position, "limit": limit, "dry_run": dry_run}
        if stop_name: params["stop_name"] = stop_name
        return fmt(await gated_call(bridge, "set_trains_limit", params))
    app.tool(name="set_trains_limit", description="Set a train-stop trains_limit (dry_run by default).")(set_trains_limit)

    async def set_constant_combinator(
        surface: str = "nauvis",
        position: dict[str, Any] | None = None,
        signals: list[dict[str, Any]] | None = None,
        dry_run: bool = True,
    ) -> str:
        """Set a constant combinator's signals via logistic section slots (2.1 API)."""
        if not position or not signals:
            raise ToolError("position and signals are required")
        return fmt(await gated_call(bridge, "set_constant_combinator", {"surface": surface, "position": position, "signals": signals, "dry_run": dry_run}))
    app.tool(name="set_constant_combinator", description="Set constant combinator signals (dry_run by default).")(set_constant_combinator)

    async def inspect_signal_chain(
        surface: str = "nauvis",
        c2_position: dict[str, Any] | None = None,
        c1_position: dict[str, Any] | None = None,
        stop_position: dict[str, Any] | None = None,
        stop_name: str | None = None,
        ore: str = "iron-ore",
        threshold: int | None = None,
        chests: list[dict[str, Any]] | None = None,
    ) -> str:
        """Read-only chain inspection: chest line -> C2 in/out -> C1 in/out -> stop, with P formula check."""
        if not c2_position or not c1_position or not stop_position:
            raise ToolError("c2_position, c1_position and stop_position are required")
        params: dict[str, Any] = {
            "surface": surface, "c2_position": c2_position, "c1_position": c1_position,
            "stop_position": stop_position, "ore": ore,
        }
        if stop_name: params["stop_name"] = stop_name
        if threshold: params["threshold"] = threshold
        if chests: params["chests"] = chests
        return fmt(await gated_call(bridge, "inspect_signal_chain", params))
    app.tool(name="inspect_signal_chain", description="Read-only station signal chain inspection (P formula check).")(inspect_signal_chain)
