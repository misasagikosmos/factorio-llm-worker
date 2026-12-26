import pytest

from factorio_llm_worker.bridge import Bridge, ModError, build_command, escape_lua_string, parse_envelope


def test_escape_lua_string():
    assert escape_lua_string('a\\b"c') == 'a\\\\b\\"c'


def test_build_command_shape():
    cmd = build_command("ping", {"surface": "nauvis"})
    assert cmd.startswith('/silent-command remote.call("factorio_llm_worker","rpc","ping",')
    assert '\\"surface\\"' in cmd


def test_build_command_rejects_bad_method():
    with pytest.raises(ModError):
        build_command("ping!", {})


def test_parse_envelope_ok_and_error():
    assert parse_envelope('{"ok": true, "data": {"tick": 1}}')["data"]["tick"] == 1
    with pytest.raises(ModError):
        parse_envelope("not json")


class FakeRcon:
    def __init__(self, reply):
        self.reply, self.commands = reply, []

    async def exec(self, command):
        self.commands.append(command)
        return self.reply


async def test_bridge_call_success():
    bridge = Bridge(FakeRcon('{"ok": true, "data": {"tick": 42}}'))
    assert await bridge.call("ping") == {"tick": 42}


async def test_bridge_call_mod_error():
    bridge = Bridge(FakeRcon('{"ok": false, "error": "unknown method"}'))
    with pytest.raises(ModError, match="unknown method"):
        await bridge.call("nope")


async def test_bridge_call_empty_reply():
    bridge = Bridge(FakeRcon(""))
    with pytest.raises(ModError, match="empty response"):
        await bridge.call("ping")
