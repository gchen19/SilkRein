"""SR-1451 — the KRT engine arm on a real (toy) board, against the pinned KRT.

Live but cheap: a SR-1045 toy builds in ~1 s and KRT routes it in seconds. No
Freerouting here (the FR arms carry the ``freerouting`` marker elsewhere).
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from conftest import require_krt


@pytest.mark.timeout(600)
def test_krt_engine_routes_a_toy_and_grades_it_in_place(tmp_path):
    require_krt()
    from kicad_mcp.authoring.pcb import toys
    from kicad_mcp.autorouter.engines import route_with_engine

    b = toys.build_toy("decap_ladder", tmp_path / "toy")
    out = tmp_path / "routed" / "decap_ladder.routed.kicad_pcb"
    res = route_with_engine(b.pcb, "krt", out_pcb=out,
                            fr_route=lambda a, c, t=None: pytest.fail("FR must not run"))
    assert res["ok"] is True, res.get("reason")
    assert res["engine"] == "krt" and out.exists()
    assert out.with_suffix(".kicad_pro").exists(), "the project rides beside the routed board"
    # graded exactly like the FR path (SR-1229 verdict keys), not by KRT's summary
    for key in ("drc_before", "drc_after", "drc_delta", "drc_errors_by_type",
                "drc_errors_added_by_type", "unconnected_after", "drc_clean", "vias", "track_mm"):
        assert key in res, key
    assert isinstance(res["drc_clean"], bool)
    assert res["unconnected_after"] < len(res["drc_before"].get("unconnected_items", []) or [])
    # SR-1450: held to the board's rules on a checkout that speaks it
    from kicad_mcp.autorouter.routability import KiCadRoutingToolsBackend, _version_tuple
    if _version_tuple(KiCadRoutingToolsBackend().version) >= (0, 22):
        assert res["escalation"] == "board"
        assert res["design_rules"] is not None
    # the selector sees this arm as graded
    from kicad_mcp.autorouter.engines import m5_key
    key = m5_key(res)
    assert key is not None and key[0] == res["unconnected_after"]
