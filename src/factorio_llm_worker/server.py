"""The MCP server (stdio). One instance = one operator connection to the game.

Unlike a character-bound server, this one drives no character: tools act as
an operator over RCON, with explicit surface parameters. Construction tools
place ghosts only; nothing is spawned directly.
"""

from __future__ import annotations

import logging
import sys

from mcp.server.mcpserver import MCPServer

from . import resources
from .bridge import Bridge
from .config import make_bridge
from .tools import register_all

INSTRUCTIONS = """\
You are an operator for a live Factorio 2.1 game, acting over RCON via the
factorio-llm-worker mod. You drive no character; tools take explicit
coordinates / station names / surfaces. Coordinates are map tiles: x grows
east, y grows SOUTH. Item names are internal names ("iron-ore").
Construction is ghost-only: robots build what you place as ghosts. Always
prefer dry_run / read tools before write tools, and verify after writing.
"""


def build_app(bridge: Bridge | None = None) -> MCPServer:
    app = MCPServer(name="factorio-llm-worker", version="0.1.0", instructions=INSTRUCTIONS)
    register_all(app, bridge or make_bridge())
    resources.register_resources(app)
    return app


def run() -> None:
    logging.basicConfig(level=logging.INFO, stream=sys.stderr,
                        format="[factorio-llm-worker] %(message)s")
    build_app().run()

