"""Bridge: RCON -> remote.call("factorio_llm_worker", "rpc", ...).

The mod side answers with a JSON envelope {ok, data|error}. This module is
the only place that knows the wire shape; tools call bridge.call(method, params).
"""

from __future__ import annotations

import json
import re
from typing import Any

from .rcon import RconClient

MOD_INTERFACE = "factorio_llm_worker"
_METHOD_RE = re.compile(r"^[a-z_][a-z0-9_]*$")


class ModError(Exception):
    """An error reported by the game side, or a protocol failure."""


def escape_lua_string(s: str) -> str:
    """Escape a string for a double-quoted Lua literal (JSON output has no
    raw control characters, so backslash and quote suffice)."""
    return s.replace("\\", "\\\\").replace('"', '\\"')


def parse_envelope(raw: str) -> dict[str, Any]:
    try:
        env = json.loads(raw)
    except json.JSONDecodeError as e:
        raise ModError(f"invalid protocol response from the game: {raw[:200]!r}") from e
    if not isinstance(env, dict) or "ok" not in env:
        raise ModError(f"invalid protocol envelope: {raw[:200]!r}")
    return env


def build_command(method: str, params: dict[str, Any] | None) -> str:
    if not _METHOD_RE.match(method):
        raise ModError(f"invalid method name: {method!r}")
    payload = escape_lua_string(json.dumps(params or {}, separators=(",", ":")))
    return f'/silent-command remote.call("{MOD_INTERFACE}","rpc","{method}","{payload}")'


class Bridge:
    def __init__(self, rcon: RconClient):
        self.rcon = rcon

    async def call(self, method: str, params: dict[str, Any] | None = None) -> Any:
        raw = await self.rcon.exec(build_command(method, params))
        if not raw:
            raise ModError(
                "empty response from the game - is the factorio-llm-worker mod "
                "installed and enabled on the server?"
            )
        env = parse_envelope(raw)
        if not env["ok"]:
            raise ModError(str(env.get("error", "unknown error")))
        return env.get("data", {})
