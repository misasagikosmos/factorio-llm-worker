"""Perception tools: ping, survey_terrain / survey_resources / survey_infra, describe_prototype."""

from __future__ import annotations

from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from ..bridge import Bridge, ModError
from ..facts import facts_from_describe_prototype
from .common import check_protocol_data, fmt, gated_call


def register(app: MCPServer, bridge: Bridge) -> None:
    async def ping() -> str:
        """Check the game connection and the mod's version."""
        try:
            data = await bridge.call("ping")
        except ModError as e:
            raise ToolError(str(e)) from e
        check_protocol_data(data)
        return fmt(data)
    app.tool(name="ping", description="Check the game connection and the mod's version.")(ping)

    async def survey_terrain(surface: str = "nauvis", area: dict[str, Any] | None = None, limit: int = 500) -> str:
        """Survey terrain and obstacles in an area: tile counts (water/cliff), entity census, obstacle list."""
        if not area:
            raise ToolError("area is required: {left_top: {x, y}, right_bottom: {x, y}}")
        return fmt(await gated_call(bridge, "survey_terrain", {"surface": surface, "area": area, "limit": limit}))
    app.tool(name="survey_terrain", description="Survey terrain/obstacles in an area.")(survey_terrain)

    async def survey_resources(surface: str = "nauvis", area: dict[str, Any] | None = None, limit: int = 500) -> str:
        """Survey resource patches in an area: per-resource bbox, tile count, total/min/max amount."""
        if not area:
            raise ToolError("area is required: {left_top: {x, y}, right_bottom: {x, y}}")
        return fmt(await gated_call(bridge, "survey_resources", {"surface": surface, "area": area, "limit": limit}))
    app.tool(name="survey_resources", description="Survey resource patches (bbox/amount) in an area.")(survey_resources)

    async def survey_infra(surface: str = "nauvis", area: dict[str, Any] | None = None, limit: int = 500, near: dict[str, Any] | None = None, items: list[str] | None = None) -> str:
        """Survey infrastructure in an area: rails, power networks/poles, powered roboports, logistics networks."""
        if not area:
            raise ToolError("area is required: {left_top: {x, y}, right_bottom: {x, y}}")
        params: dict[str, Any] = {"surface": surface, "area": area, "limit": limit}
        if near is not None: params["near"] = near
        if items is not None: params["items"] = items
        return fmt(await gated_call(bridge, "survey_infra", params))
    app.tool(name="survey_infra", description="Survey rails/power/roboports/logistics in an area.")(survey_infra)

    async def describe_prototype(name: str, surface: str = "nauvis", area: dict[str, Any] | None = None) -> str:
        """Read entity prototype facts (energy_usage, mining_speed, max_distance, ...). Never hardcode these."""
        params: dict[str, Any] = {"name": name, "surface": surface}
        if area is not None: params["area"] = area
        return fmt(await gated_call(bridge, "describe_prototype", params))
    app.tool(name="describe_prototype", description="Read entity prototype facts by name.")(describe_prototype)

    async def probe_prototypes(names: list[str], surface: str = "nauvis") -> str:
        """Probe several prototypes and normalize them into planner fact entries.

        Each name is looked up with describe_prototype; failures are reported
        per-name as presence ABSENT/ERROR instead of failing the whole batch,
        and only fields actually present become facts (never guessed).
        Pass the returned 'facts' mapping into plan_mine / plan_station.
        """
        if not names:
            raise ToolError("names is required: list of entity prototype names")
        facts: dict[str, Any] = {}
        report: dict[str, Any] = {}
        for name in names:
            try:
                payload = await gated_call(bridge, "describe_prototype", {"name": name, "surface": surface})
            except ToolError as exc:
                report[name] = {"presence": "ERROR", "error": str(exc)}
                continue
            normalized = facts_from_describe_prototype(payload)
            if normalized:
                facts.update(normalized)
                report[name] = {"presence": "PRESENT", "facts": normalized}
            else:
                report[name] = {"presence": "ABSENT", "reason": "describe_prototype returned no usable fields"}
        return fmt({"facts": facts, "report": report})
    app.tool(name="probe_prototypes", description="Probe prototypes and normalize into planner facts (P1 input pipe).")(probe_prototypes)

