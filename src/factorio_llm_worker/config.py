"""RCON connection configuration: the single source for FACTORIO_RCON_* env vars."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Mapping

from .bridge import Bridge
from .rcon import RconClient


@dataclass(frozen=True)
class RconConfig:
    host: str = "127.0.0.1"
    port: int = 27015
    password: str = ""

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> RconConfig:
        env = os.environ if env is None else env
        return cls(
            host=env.get("FACTORIO_RCON_HOST", "127.0.0.1"),
            port=int(env.get("FACTORIO_RCON_PORT", "27015")),
            password=env.get("FACTORIO_RCON_PASSWORD", ""),
        )


def make_bridge(config: RconConfig | None = None) -> Bridge:
    config = config or RconConfig.from_env()
    return Bridge(RconClient(host=config.host, port=config.port, password=config.password))

