from factorio_llm_worker.config import RconConfig, make_bridge
from factorio_llm_worker.rcon import RconClient


def test_from_env_defaults():
    cfg = RconConfig.from_env({})
    assert (cfg.host, cfg.port, cfg.password) == ("127.0.0.1", 27015, "")


def test_from_env_overrides():
    cfg = RconConfig.from_env({
        "FACTORIO_RCON_HOST": "example",
        "FACTORIO_RCON_PORT": "1234",
        "FACTORIO_RCON_PASSWORD": "secret",
    })
    assert (cfg.host, cfg.port, cfg.password) == ("example", 1234, "secret")


def test_make_bridge_uses_config():
    bridge = make_bridge(RconConfig(host="h", port=9, password="p"))
    assert isinstance(bridge.rcon, RconClient)
    assert (bridge.rcon.host, bridge.rcon.port, bridge.rcon.password) == ("h", 9, "p")

