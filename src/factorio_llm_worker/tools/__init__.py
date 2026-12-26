"""MCP tool packages. register_all wires every domain module; Phase 1a: ping only."""

from __future__ import annotations

from mcp.server.mcpserver import MCPServer

from ..bridge import Bridge
from . import discovery, haul, joint, perception, placement, planning, rails, station, verify
from .. import candidates


def register_all(app: MCPServer, bridge: Bridge) -> None:
    perception.register(app, bridge)
    placement.register(app, bridge)
    planning.register(app, bridge)
    candidates.register(app, bridge)
    station.register(app, bridge)
    rails.register(app, bridge)
    discovery.register(app, bridge)
    joint.register(app, bridge)
    verify.register(app, bridge)
    haul.register(app, bridge)

