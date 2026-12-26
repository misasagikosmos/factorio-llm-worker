"""P4 world model: evidence-gated compilation of discovery into a MineProblem.

Planning must never consume a patch whose boundary is not proven closed.
This module is the single gate between raw perception (discovery / survey
payloads) and the candidate generator: it checks the four evidence flags,
visibility and completeness, and compiles an explicit MineProblem with
declared unknowns (satellite components, missing terrain/infra surveys)
rather than letting the generator guess.
"""

from __future__ import annotations

from typing import Any


def evidence_gate(patch: Any) -> dict[str, Any]:
    """Decide whether a discovery result may feed planning.

    Allowed only when discovery is COMPLETE: halo ring fully observed,
    all four evidence flags true, visibility COMPLETE and at least one
    tile found. Anything else is INSUFFICIENT_EVIDENCE with reasons --
    never a silent pass on a truncated or fog-bound patch.
    """
    if not isinstance(patch, dict):
        return {"allowed": False, "status": "INSUFFICIENT_EVIDENCE",
                "reasons": ["discovery result is not a mapping"]}
    reasons: list[str] = []
    if patch.get("status") != "COMPLETE":
        reasons.append(f"discovery status is {patch.get('status')!r}, not COMPLETE")
    evidence = patch.get("evidence") or {}
    for flag in ("payload_complete", "boundary_closed", "component_resolved", "snapshot_consistent"):
        if evidence.get(flag) is not True:
            reasons.append(f"evidence.{flag} is not true")
    if evidence.get("visibility") != "COMPLETE":
        reasons.append(f"visibility is {evidence.get('visibility')!r}, not COMPLETE")
    if not isinstance(patch.get("tiles"), int) or patch["tiles"] <= 0:
        reasons.append("no resource tiles in discovery result")
    if not isinstance(patch.get("tile_bbox"), dict):
        reasons.append("discovery result has no tile_bbox")
    return {
        "allowed": not reasons,
        "status": "ALLOWED" if not reasons else "INSUFFICIENT_EVIDENCE",
        "reasons": reasons,
        "evidence": evidence,
    }


def compile_mine_problem(
    patch: Any,
    *,
    terrain: dict[str, Any] | None = None,
    infra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compile a discovery result into a planning problem, or refuse.

    When the gate passes, returns the problem with the untruncated point
    list (internal use only -- tool wrappers must strip it before
    forwarding) and an explicit unknowns list. When it fails, returns
    only the gate and unknowns, never points.
    """
    gate = evidence_gate(patch)
    unknowns: list[str] = []
    if isinstance(patch, dict):
        if patch.get("nearby_components"):
            unknowns.append(
                f"{len(patch['nearby_components'])} nearby component(s) inside halo not in main patch"
            )
        if patch.get("uncharted_chunks"):
            unknowns.append(f"{len(patch['uncharted_chunks'])} uncharted chunk(s) near patch")
    if terrain is None:
        unknowns.append("no terrain survey supplied")
    if infra is None:
        unknowns.append("no infra survey supplied")
    if not gate["allowed"]:
        return {"status": "INSUFFICIENT_EVIDENCE", "gate": gate, "unknowns": unknowns}
    return {
        "status": "OK",
        "gate": gate,
        "unknowns": unknowns,
        "resource_name": patch.get("resource_name"),
        "surface": patch.get("surface", "nauvis"),
        "tile_bbox": patch.get("tile_bbox"),
        "build_region": patch.get("build_region"),
        "halo": patch.get("halo"),
        "tiles": patch.get("tiles"),
        "total_amount": patch.get("total_amount"),
        "points": patch.get("points", []),
        "nearby_components": patch.get("nearby_components", []),
    }


def survey_evidence(resources: Any) -> dict[str, Any]:
    """Evidence status of a survey_resources payload (P4 gate for plan_mine)."""
    if not isinstance(resources, dict):
        return {"allowed": False, "status": "INSUFFICIENT_EVIDENCE",
                "reasons": ["resources payload is not a mapping"]}
    reasons: list[str] = []
    meta = resources.get("meta") or {}
    if meta.get("truncated"):
        reasons.append("resource survey list was truncated; partial denominator is not used")
    if not isinstance(resources.get("list"), list) or not resources["list"]:
        reasons.append("no per-point resource list in survey payload")
    return {
        "allowed": not reasons,
        "status": "ALLOWED" if not reasons else "INSUFFICIENT_EVIDENCE",
        "reasons": reasons,
    }
