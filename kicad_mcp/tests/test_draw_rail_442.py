"""#442 — a spec ``draw`` ``rail`` entry draws a net as one trunk with a tap per pin.

The carrier: a connector pin and three shunt caps on one signal net ``SIG``, every
part pinned (``sch_at_mm``). Four pins is over ``max_wire_fanout`` (3), so with no
entry the router labels ``SIG`` at every pin; a ``rail`` entry claims it and draws
it. The netlist is checked through kicad-cli each time: a rail must neither short
nor open the net.
"""
from __future__ import annotations

import copy
import shutil

import pytest
from silkroute.schematic.authoring.sch_gd.layer2_templates import user_rail

from kicad_mcp.authoring.sch_gd.diagnostics import Diagnostics
from kicad_mcp.authoring.sch_gd.glue import _run_once
from kicad_mcp.authoring.sch_gd.verification import netlist as N

_KICAD = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli")


def _part(ref, symbol, value, at, rot):
    fp = ("Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical"
          if ref.startswith("J") else "0805")
    return {"ref": ref, "value": value, "footprint": fp, "symbol": symbol,
            "sch_at_mm": at, "sch_rotation_deg": rot,
            **({"role": "connector"} if ref.startswith("J") else {})}


def _spec(draw=None, pin_c3=True) -> dict:
    spec_nets = [{"name": "SIG", "nodes": [["J1", "1"], ["C1", "1"], ["C2", "1"], ["C3", "1"]]},
                 {"name": "GND", "nodes": [["J1", "2"], ["C1", "2"], ["C2", "2"], ["C3", "2"]]}]
    parts = [_part("J1", "Connector_Generic:Conn_01x02", "Conn_01x02", [101.6, 101.6], 180)]
    for i, x in enumerate((115.57, 125.73, 135.89), start=1):
        parts.append(_part(f"C{i}", "Device:C", "100nF", [x, 107.95], 0))
    if not pin_c3:
        # a resistor no motif poses (the decoupler would pose a cap, and a part
        # posed earlier in the pass may carry a rail)
        parts[3] = {"ref": "R3", "value": "10k", "footprint": "0805", "symbol": "Device:R"}
        for n in spec_nets:
            n["nodes"] = [["R3", p] if r == "C3" else [r, p] for r, p in n["nodes"]]
    spec = {"parts": parts, "nets": spec_nets, "board": {"layers": 2, "size_mm": [40, 30]}}
    if draw is not None:
        spec["draw"] = draw
    return spec


def _emit(spec, tmp_path):
    diag = Diagnostics()
    res = _run_once(copy.deepcopy(spec), diag=diag)
    nl, _meta = N.emitted_netlist_kicadcli(res, tmp_path, "t", with_pro=True)
    ok, diff = N.compare(nl, N.spec_netlist(spec))
    assert ok, diff
    recs = [r for r in diag.records if r.component == "user_pose"
            and r.rule == "spec_draw_rail"]
    return res, recs


@_KICAD
def test_without_a_rail_the_four_pin_net_is_labelled(tmp_path):
    res, recs = _emit(_spec(), tmp_path)
    assert recs == []
    assert res.net_render["SIG"] == "label"


@_KICAD
def test_a_rail_entry_draws_and_claims_the_net(tmp_path):
    res, recs = _emit(_spec([{"rail": "SIG"}]), tmp_path)
    assert recs and recs[-1].decision == "posed", [r.rationale for r in recs]
    assert recs[-1].features["claimed"] == ["SIG"]
    assert res.net_render["SIG"] == "template"
    wires = [w for w in res.geometry.wires if w.net == "SIG"]
    assert wires and all(w.a[0] == w.b[0] or w.a[1] == w.b[1] for w in wires)
    # one name at most, and it sits on the rail's end, not on every pin
    names = [g for g in res.geometry.labels if g.net == "SIG"]
    assert len(names) <= 1
    ends = {p for w in wires for p in (w.a, w.b)}
    assert all(tuple(g.at) in ends for g in names)


@_KICAD
def test_a_rail_through_an_unpinned_part_declines(tmp_path):
    res, recs = _emit(_spec([{"rail": "SIG"}], pin_c3=False), tmp_path)
    assert recs and recs[-1].decision == "declined"
    assert "not pinned" in recs[-1].rationale and "R3" in recs[-1].rationale
    assert res.net_render["SIG"] == "label"          # the router owns it, as before


@_KICAD
def test_a_rail_on_a_power_net_declines(tmp_path):
    _res, recs = _emit(_spec([{"rail": "GND"}]), tmp_path)
    assert recs and recs[-1].decision == "declined"
    assert "power symbols" in recs[-1].rationale


@pytest.mark.parametrize("entry, needle", [
    ({"rail": "SIG", "via": 1}, "unknown key"),
    ({"rail": ""}, "non-empty"),
    ({"rail": "SIG", "axis": "x"}, "'axis'"),
    ({"rail": "SIG", "at_mm": 10}, "needs 'axis'"),
    ({"rail": "SIG", "axis": "h", "at_mm": True}, "'at_mm'"),
])
def test_rail_keys_are_checked(entry, needle):
    assert needle in (user_rail.rail_keys_error(entry) or "")


def test_a_good_rail_entry_has_no_key_error():
    assert user_rail.rail_keys_error({"rail": "SIG", "axis": "v", "at_mm": 12.7}) is None


def test_a_tap_never_turns_back_through_its_own_part():
    # a pin pointing down (+y) cannot reach a trunk above it without crossing its body
    assert user_rail._tap((0.0, 0.0), (0, 1), "h", -5.08, 0.0) is None
    pts, foot = user_rail._tap((0.0, 0.0), (0, 1), "h", 5.08, 0.0)
    assert pts == [(0.0, 0.0), (0.0, 5.08)] and foot == (0.0, 5.08)
    # a pin parallel to the trunk leaves outward by the stub, then turns once
    pts, foot = user_rail._tap((0.0, 0.0), (1, 0), "h", 5.08, 2.54)
    assert pts == [(0.0, 0.0), (2.54, 0.0), (2.54, 5.08)] and foot == (2.54, 5.08)


def test_a_rail_segment_may_not_touch_a_foreign_pin_or_run_along_its_own():
    obs = user_rail._Obstacles(
        bodies=[], wires=[],
        pin_lines=[((0.0, 0.0), (0.0, -2.54), "SIG"), ((5.08, 0.0), (5.08, -2.54), "OTHER")])
    own = {(0.0, 0.0)}
    assert obs.seg_error((0.0, 0.0), (0.0, 5.08), "SIG", own) is None     # leaves outward
    assert "own pin" in obs.seg_error((0.0, 2.54), (0.0, -1.27), "SIG", own)
    assert "OTHER" in obs.seg_error((-2.54, 0.0), (7.62, 0.0), "SIG", own)
