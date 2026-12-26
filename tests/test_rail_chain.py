"""Python-side chain driver test for tools/rails.py with a scripted fake bridge."""

import json

import pytest

from factorio_llm_worker.tools.rails import register
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError


class ScriptedBridge:
    """Answers ping; then rail_extend_greedy calls from a script of (matcher, response)."""

    def __init__(self, script):
        self.script = list(script)
        self.calls = []

    async def call(self, method, params=None):
        if method == "ping":
            return {"protocol_version": 1, "factorio_version": "2.1.28", "tick": 1}
        self.calls.append((method, params or {}))
        for i, (matcher, response) in enumerate(self.script):
            if matcher(params or {}):
                del self.script[i]  # consume: polls must progress through the script
                if isinstance(response, Exception):
                    raise response
                return response
        raise AssertionError(f"unscripted call: {method} {params}")


def build_app(bridge):
    app = MCPServer("test")
    register(app, bridge)
    return app


async def test_chain_places_two_steps_and_polls_for_build():
    def preview_from(pos):
        return lambda p: p.get("dry_run") and p.get("from", {}).get("position") == pos
    def apply_from(pos):
        return lambda p: not p.get("dry_run") and p.get("from", {}).get("position") == pos

    bridge = ScriptedBridge([
        (preview_from({"x": 453, "y": 75}), {"status": "preview", "candidates": [{"name": "curved-rail-a"}]}),
        (apply_from({"x": 453, "y": 75}), {"status": "placed", "verified": True, "placed_position": {"x": 453, "y": 72}}),
        # First poll: ghost not built yet -> handler errors; second poll: built.
        (preview_from({"x": 453, "y": 72}), ToolError("no rail entity at from.position")),
        (preview_from({"x": 453, "y": 72}), {"status": "preview", "candidates": [{"name": "straight-rail"}]}),  # poll: built
        (preview_from({"x": 453, "y": 72}), {"status": "preview", "candidates": [{"name": "straight-rail"}]}),  # step 2 preview
        (apply_from({"x": 453, "y": 72}), {"status": "placed", "verified": True, "placed_position": {"x": 451, "y": 72}}),
        (preview_from({"x": 451, "y": 72}), {"status": "preview", "candidates": [{"name": "straight-rail"}]}),  # poll: second segment built
    ])
    app = build_app(bridge)
    result = await app.call_tool("rail_extend_chain", {"from_": {"position": {"x": 453, "y": 75}}, "max_steps": 2, "poll_interval_s": 0, "build_timeout_s": 5})
    data = json.loads(result.content[0].text)
    assert data["completed_steps"] == 2
    assert data["stopped_reason"] == "max_steps"
    assert data["steps"][0]["placed_position"] == {"x": 453, "y": 72}
    assert data["steps"][1]["placed_position"] == {"x": 451, "y": 72}
