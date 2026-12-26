"""P2 multi-candidate generation + scoring tests (incl. iron-532 replay)."""

import json
from pathlib import Path

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from factorio_llm_worker.candidates import generate_mine_candidates, score_candidate


def _fixture():
    return json.loads((Path(__file__).parent / "fixtures" / "scenario_iron_532.json").read_text())


def _gen(target=0.8, **kwargs):
    d = _fixture()
    return generate_mine_candidates(
        resources=d["world_snapshot"]["survey_resources"],
        resource_name="iron-ore",
        output_rate_per_drill=0.5,
        coverage_target=target,
        **kwargs,
    )


def test_all_strategies_enumerated_and_validated():
    result = _gen(target=0.4)
    assert [c["strategy"] for c in result["candidates"]] == ["edge_fill", "grid", "dense_rows", "packed", "point_greedy"]
    by_strategy = {c["strategy"]: c for c in result["candidates"]}
    assert by_strategy["edge_fill"]["metrics"]["drills"] == 12
    assert by_strategy["edge_fill"]["metrics"]["coverage"] == pytest.approx(0.5111, abs=1e-4)  # 5x5 mining area (was 0.2476 at mining_area=3)
    assert by_strategy["packed"]["metrics"]["drills"] == 40
    # Coverage improves monotonically with density, conflicts stay zero except packed.
    covs = [by_strategy[s]["metrics"]["coverage"] for s in ("edge_fill", "grid", "dense_rows", "packed")]
    assert covs == sorted(covs)
    assert by_strategy["packed"]["metrics"]["output_tile_conflicts"] == 40
    assert by_strategy["dense_rows"]["metrics"]["output_tile_conflicts"] == 0


def test_hard_constraint_overrides_high_score():
    result = _gen(target=0.4)
    by_strategy = {c["strategy"]: c for c in result["candidates"]}
    packed = by_strategy["packed"]
    # With the correct 5x5 mining area, density alone no longer out-scores
    # every sparser sweep; the hard constraints (below) are what keep
    # packed/grid/dense_rows out of the selection, not the score.
    assert packed["feasible"] is False  # structurally infeasible
    assert any(c["rule_id"] == "structural.output_tiles_free" and c["status"] == "FAIL" for c in packed["hard_constraints"])
    # bbox-sweep strategies all place drills whose mining area contains no
    # resource tile on this sparse patch, so drills_on_resource fails for
    # them; the P5 point-driven strategy is effective by construction.
    for cand in result["candidates"]:
        if cand["strategy"] == "point_greedy":
            assert cand["feasible"] is True and cand["metrics"]["ineffective_drills"] == 0
        else:
            assert any(c["rule_id"] == "structural.drills_on_resource" and c["status"] == "FAIL" for c in cand["hard_constraints"])
    assert result["status"] == "OK"
    assert result["selected"]["strategy"] == "point_greedy"


def test_point_greedy_feasible_at_high_target():
    result = _gen(target=0.8)
    assert result["status"] == "OK"
    assert result["selected"]["strategy"] == "point_greedy"
    assert result["selected"]["metrics"]["coverage"] >= 0.8
    # Every bbox-sweep strategy still fails the 0.8 target.
    assert all(not c["feasible"] for c in result["candidates"] if c["strategy"] != "point_greedy")


def test_insufficient_evidence_when_truncated():
    d = _fixture()
    survey = json.loads(json.dumps(d["world_snapshot"]["survey_resources"]))
    survey["meta"]["truncated"] = True
    result = generate_mine_candidates(resources=survey, resource_name="iron-ore", coverage_target=0.4)
    assert result["status"] == "INSUFFICIENT_EVIDENCE"
    assert result["selected"] is None
    assert all(c["check_results"][0]["status"] == "UNKNOWN" for c in result["candidates"])


def test_strategy_subset_and_unknown_strategy():
    result = _gen(target=0.4, strategies=["grid"])
    assert [c["strategy"] for c in result["candidates"]] == ["grid"]
    with pytest.raises(ToolError):
        _gen(strategies=["teleport"])


def test_score_candidate_is_deterministic_and_weighted():
    metrics = {"coverage": 0.6, "weighted_coverage": 0.7, "drills": 10, "throughput_ratio": 0.5}
    assert score_candidate(metrics) == pytest.approx(100 * 0.6 + 50 * 0.7 + 10 * 0.6 / 10)
    assert score_candidate(metrics) == score_candidate(metrics)
    over = score_candidate({**metrics, "throughput_ratio": 1.5})
    assert over < score_candidate(metrics)
    with pytest.raises(ToolError):
        score_candidate(metrics, weights={"coverage": -1})


def test_drills_on_resource_hard_constraint_present():
    result = _gen(target=0.4)
    for candidate in result["candidates"]:
        assert any(c["rule_id"] == "structural.drills_on_resource" for c in candidate["hard_constraints"])
        assert "ineffective_drills" in candidate["metrics"]


def test_throughput_ratio_uses_dual_single_sided_trunk_capacity():
    # Dual trunk = two single-sided lines = belt_throughput total,
    # not 2 * belt_throughput (each line uses one lane).
    result = _gen(target=0.4, belt_throughput=45.0)
    cand = next(c for c in result["candidates"] if c["strategy"] == "point_greedy")
    assert cand["metrics"]["throughput_ratio"] == pytest.approx(
        cand["metrics"]["drills"] * 0.5 / 45.0)
