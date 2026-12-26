import pytest

from factorio_llm_worker.resources import KNOWLEDGE_DIR, load_manifest, register_resources
from factorio_llm_worker.server import build_app

EXPECTED_TOPICS = {"mining", "belts", "power", "logistics", "rails", "station"}


def test_manifest_covers_all_topics_with_existing_files():
    entries = load_manifest()
    assert {e["topic"] for e in entries} == EXPECTED_TOPICS
    assert all(e["version"] == "2.1.28" for e in entries)
    for entry in entries:
        assert (KNOWLEDGE_DIR / entry["file"]).is_file()


def test_load_manifest_rejects_missing_file(tmp_path):
    manifest = tmp_path / "manifest.json"
    manifest.write_text('{"topics": [{"topic": "x", "file": "nope.md", "version": "2.1.28", "description": "d", "sources": ["s"]}]}')
    with pytest.raises(ValueError, match="missing file"):
        load_manifest(manifest)


class FakeBridge:
    async def call(self, method, params=None):
        if method == "ping":
            return {"protocol_version": 1, "factorio_version": "2.1.28", "tick": 7}
        return {"method": method, "params": params}


async def test_build_app_registers_ping_and_six_resources():
    app = build_app(FakeBridge())
    assert [t.name for t in await app.list_tools()] == [
        "ping", "survey_terrain", "survey_resources", "survey_infra", "describe_prototype", "probe_prototypes",
        "place_ghost_checked", "build_plan_ghosts", "plan_mine", "plan_station", "plan_mine_candidates", "configure_station_chain", "wire_connect", "set_trains_limit", "set_constant_combinator", "inspect_signal_chain", "rail_extend_greedy", "rail_extend_chain", "discover_resource_patch", "plan_mine_at", "plan_mine_joint", "verify_mine_build", "plan_haul",
    ]
    resources = await app.list_resources()
    assert {r.name for r in resources} == EXPECTED_TOPICS
    assert {str(r.uri) for r in resources} == {
        f"factorio-llm-worker://knowledge/{t}" for t in EXPECTED_TOPICS
    }


async def test_resource_read_returns_markdown():
    app = build_app(FakeBridge())
    contents = await app.read_resource("factorio-llm-worker://knowledge/mining")
    text = "".join(getattr(c, "content", "") for c in contents)
    assert "钻机" in text


async def test_ping_tool_gates_and_returns_data():
    app = build_app(FakeBridge())
    result = await app.call_tool("ping", {})
    assert '"tick": 7' in result.content[0].text

