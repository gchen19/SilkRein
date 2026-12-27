"""Tests for Route Guide -> RoutingIntent corridor compilation."""
from __future__ import annotations

import pytest
from silkrein.route.autorouter.guide import compile_route_guide, guide_width_mm
from silkrein.route.intent import validate_intent
from silkrein.route.intent_krt import compile_intent_krt


def test_guide_width_formula():
    assert abs(guide_width_mm(0.2, 0.15, 2) - ((0.35 / 2) * 1.3)) < 1e-9
    # floored at one track width when the formula gets narrower than a track
    assert guide_width_mm(0.2, 0.15, 4) == 0.2
    assert guide_width_mm(0.2, 0.15, 8) == 0.2


def test_compile_route_guide_intent_and_krt():
    pts = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0)]
    intent, report = compile_route_guide(pts, nets=("USB_D_P", "USB_D_N"),
                                         track_mm=0.2, clearance_mm=0.15, layers=2)
    assert len(intent.corridors) == 2
    assert report["width_mm"] == pytest.approx((0.35 / 2) * 1.3, abs=1e-4)
    restored, errors = validate_intent(intent.to_json())
    assert errors == []
    assert len(restored.corridors) == 2
    krt, ignored = compile_intent_krt(restored)
    assert len(krt.regions) == 2
    assert all(r.kind == "corridor" for r in krt.regions)
    assert ignored == []


def test_hard_guide_is_reported_ignored_by_krt():
    intent, report = compile_route_guide([(0, 0), (5, 0)], hard=True)
    assert report["hard"] is True
    _krt, ignored = compile_intent_krt(intent)
    assert any("hard" in e["field"] for e in ignored)


def test_hard_guide_compiles_keepin_walls_not_just_soft_costs():
    intent, report = compile_route_guide([(0, 0), (10, 0)],
                                         nets=("SIG",), hard=True)
    assert report["hard"] is True and report["walls"] == 2
    assert len(intent.corridors) == 1 and len(intent.keepouts) == 2
    assert all(k.hard and not k.nets for k in intent.keepouts)


def test_route_guide_hard_refuses_krt():
    from silkrein.server.tools.routing_guide import route_guide
    got = route_guide("x.kicad_pcb", [(0, 0), (10, 0)], ["SIG"],
                      hard=True, engine="krt")
    assert got["ok"] is False and got["error"] == "hard_corridor_needs_dsn"


def test_dict_waypoints_and_short_guide_errors():
    intent, _ = compile_route_guide([{"x": 1.0, "y": 2.0}, {"x": 3.0, "y": 2.0}])
    assert len(intent.corridors) == 1
    with pytest.raises(ValueError):
        compile_route_guide([(0, 0)])


def test_mcp_route_guide_is_registered():
    import asyncio

    from silkrein.server.tools.routing_guide import route_guide as tool

    from kicad_mcp import server

    names = {t.name for t in asyncio.run(server.mcp.list_tools())}
    assert "route_guide" in names and callable(tool)
