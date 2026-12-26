"""P4 world-model evidence gate + problem compilation tests."""

from factorio_llm_worker.world_model import compile_mine_problem, evidence_gate, survey_evidence


def _complete_patch(**overrides):
    patch = {
        "status": "COMPLETE", "tiles": 862, "tile_bbox": {"x_min": 509, "y_min": -107, "x_max": 548, "y_max": -65},
        "build_region": {"x_min": 504, "y_min": -112, "x_max": 553, "y_max": -60},
        "resource_name": "iron-ore", "halo": 5, "points": [{"name": "iron-ore", "position": {"x": 509.5, "y": -106.5}, "amount": 100}],
        "evidence": {"payload_complete": True, "boundary_closed": True, "component_resolved": True,
                     "snapshot_consistent": True, "visibility": "COMPLETE"},
        "nearby_components": [{"tiles": 30, "tile_bbox": {"x_min": 550, "y_min": -94, "x_max": 554, "y_max": -82}, "min_chebyshev_distance": 3}],
        "uncharted_chunks": [],
    }
    patch.update(overrides)
    return patch


def test_gate_allows_complete_patch():
    gate = evidence_gate(_complete_patch())
    assert gate["allowed"] is True and gate["status"] == "ALLOWED" and gate["reasons"] == []


def test_gate_rejects_budget_exhausted_and_partial():
    for status in ("BUDGET_EXHAUSTED", "PARTIAL_VISIBILITY", "NO_RESOURCE_FOUND"):
        gate = evidence_gate(_complete_patch(status=status))
        assert gate["allowed"] is False and gate["status"] == "INSUFFICIENT_EVIDENCE"
        assert gate["reasons"]


def test_gate_rejects_missing_evidence_flag_and_fog():
    patch = _complete_patch()
    patch["evidence"]["boundary_closed"] = False
    assert evidence_gate(patch)["allowed"] is False
    patch = _complete_patch()
    patch["evidence"]["visibility"] = "PARTIAL"
    assert evidence_gate(patch)["allowed"] is False
    assert evidence_gate(None)["allowed"] is False


def test_compile_problem_keeps_points_and_declares_unknowns():
    problem = compile_mine_problem(_complete_patch())
    assert problem["status"] == "OK" and len(problem["points"]) == 1
    assert problem["tile_bbox"]["x_min"] == 509
    assert any("nearby component" in u for u in problem["unknowns"])
    assert any("no terrain survey" in u for u in problem["unknowns"])
    assert any("no infra survey" in u for u in problem["unknowns"])


def test_compile_problem_refuses_without_points():
    problem = compile_mine_problem(_complete_patch(status="BUDGET_EXHAUSTED"))
    assert problem["status"] == "INSUFFICIENT_EVIDENCE"
    assert "points" not in problem


def test_survey_evidence_truncated_or_missing_list():
    assert survey_evidence({"meta": {"truncated": True}, "list": [{"x": 1}]})["allowed"] is False
    assert survey_evidence({"meta": {}, "list": []})["allowed"] is False
    assert survey_evidence({"meta": {}, "list": [{"x": 1}]})["allowed"] is True
