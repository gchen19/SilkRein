"""SR-2596 — the two-domain isolation floorplan, serialised for a byte comparison.

Imports nothing SR-2596 added, so it runs unchanged on the tree BEFORE the
N-domain partitioner landed. That is how the golden beside it was made
(``origin/main`` a729c616)::

    PYTHONPATH=<base>/kicad_mcp python -m tests._isolation_two_domain_snapshot > \
        tests/goldens/isolation_two_domain_2596.json

and it is what ``test_isolation_partition_2596`` re-runs on the live tree.
"""
from __future__ import annotations

import json

from kicad_mcp.authoring import parse_spec
from kicad_mcp.authoring.isolation_layout import (
    IsolationFloorplanError,
    plan_isolation_regions,
)
from kicad_mcp.authoring.isolation_rules import derive_isolation_rules


def two_domain_spec(insulation="2xMOPP", working_voltage_v=250,
                    board_size_mm=(60.0, 40.0)):
    """``test_isolation_feedforward._two_domain_spec``, verbatim — the SR-751
    fixture: MAINS and SELV joined only by an optocoupler."""
    spec = {
        "parts": [
            {"ref": "R1", "value": "10k", "footprint": "0603",
             "isolation_domain": "MAINS"},
            {"ref": "R2", "value": "10k", "footprint": "0603",
             "isolation_domain": "SELV"},
            {"ref": "U1", "value": "TLP785", "footprint": "SOIC-8",
             "isolation_rating": {
                 "type": "optocoupler", "insulation": "2xMOPP",
                 "working_voltage_v": working_voltage_v,
                 "creepage_mm": 8.0,
                 "sides": [["1", "2"], ["3", "4"]]}},
        ],
        "nets": [
            {"name": "MAINS_L", "nodes": [["R1", "1"], ["U1", "1"]]},
            {"name": "MAINS_N", "nodes": [["R1", "2"], ["U1", "2"]]},
            {"name": "SELV_OUT", "nodes": [["U1", "3"], ["R2", "1"]]},
            {"name": "SELV_GND", "nodes": [["U1", "4"], ["R2", "2"]]},
        ],
        "isolation": {"pairs": [{
            "domain_a": "MAINS", "domain_b": "SELV",
            "working_voltage_v": working_voltage_v,
            "working_voltage_basis": "rms", "insulation": insulation}]},
    }
    if board_size_mm:
        spec["board"] = {"size_mm": list(board_size_mm), "layers": 2}
    return spec


def _one(spec, **kw) -> dict:
    circuit = parse_spec(spec, strict=False)
    try:
        plan = plan_isolation_regions(circuit, derive_isolation_rules(circuit),
                                      **kw)
    except IsolationFloorplanError as exc:
        return {"refused": exc.as_dict()}
    return {"plan": plan.as_dict(), "constraints": {
        ref: {"region": list(c.region) if c.region else None,
              "x_mm": c.x_mm, "y_mm": c.y_mm, "rotation_deg": c.rotation_deg,
              "lock": c.lock, "reason": c.reason}
        for ref, c in sorted(plan.to_constraints().fixed.items())}}


def snapshot() -> str:
    """Every two-domain shape SR-751's tests exercise, as one JSON document."""
    cases: dict[str, dict] = {}
    for insulation in ("1xMOOP", "2xMOOP", "1xMOPP", "2xMOPP", "functional"):
        for axis in ("x", "y"):
            cases[f"{insulation}/{axis}"] = _one(
                two_domain_spec(insulation=insulation), axis=axis)
    cases["2xMOPP/x/margin1"] = _one(two_domain_spec(), margin_mm=1.0)
    cases["2xMOPP/y/100x30"] = _one(
        two_domain_spec(board_size_mm=(100.0, 30.0)), axis="y")
    cases["2xMOPP/x/board_rect"] = _one(
        two_domain_spec(board_size_mm=None),
        board_rect=(10.0, 5.0, 75.0, 45.0))
    cases["too_small"] = _one(two_domain_spec(board_size_mm=(9.0, 20.0)))
    narrow = two_domain_spec()
    narrow["parts"][2]["isolation_rating"].pop("creepage_mm")
    cases["barrier_too_narrow"] = _one(narrow)
    cases["certified_but_short/1xMOOP"] = _one(
        two_domain_spec(insulation="1xMOOP", board_size_mm=(40.0, 20.0)))
    return json.dumps(cases, indent=1, sort_keys=True) + "\n"


if __name__ == "__main__":
    import sys
    sys.stdout.write(snapshot())
