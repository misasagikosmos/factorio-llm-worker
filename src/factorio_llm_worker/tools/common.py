"""Shared helpers for MCP tools: output formatting, errors, and version gating."""

from __future__ import annotations

import json
from typing import Any

from mcp.server.mcpserver.exceptions import ToolError

from ..bridge import Bridge, ModError

MIN_PROTOCOL = 1
SUPPORTED_FACTORIO_PREFIX = "2.1"


def fmt(data: Any) -> str:
    return json.dumps(data, indent=2, sort_keys=True)


def check_protocol_data(data: Any) -> None:
    """Validate a ping payload against the protocol/factorio gates."""
    if not isinstance(data, dict):
        raise ToolError(f"ping returned unexpected payload: {data!r}")
    protocol = data.get("protocol_version")
    if not isinstance(protocol, int) or protocol < MIN_PROTOCOL:
        raise ToolError(
            f"mod protocol_version {protocol!r} is below required {MIN_PROTOCOL} "
            "- update the factorio-llm-worker mod"
        )
    factorio = str(data.get("factorio_version", ""))
    if not factorio.startswith(SUPPORTED_FACTORIO_PREFIX):
        raise ToolError(
            f"unsupported Factorio version {factorio!r} "
            f"(need {SUPPORTED_FACTORIO_PREFIX}.*)"
        )


async def require_protocol(bridge: Bridge) -> dict[str, Any]:
    """Call ping and enforce the version gates; return the ping payload."""
    try:
        data = await bridge.call("ping")
    except ModError as e:
        raise ToolError(str(e)) from e
    check_protocol_data(data)
    return data


async def gated_call(bridge: Bridge, method: str, params: dict[str, Any] | None = None) -> Any:
    """Gate-check the mod version, then call a handler. Use for future tools."""
    await require_protocol(bridge)
    try:
        return await bridge.call(method, params)
    except ModError as e:
        raise ToolError(str(e)) from e

