"""SR-3608 — an own-net via field + same-net landing pour on a DC-rail exposed pad.

SR-3523 refused the ground via field on an exposed pad that is not ground, and
said why. That is right for a switching node (the TPS61235's RWL0009A bar is
SW: vias and copper there add dv/dt area) and wrong for a DC rail (a SOT-223 /
DPAK tab on VOUT is the regulator's main heat path). The ruling on SR-3523
(George, 12-11): refuse and say why now, and work the hybrid path, "since all
designs will require different copper work".

Measured before the change (main fcf7c5636, ``build_project(...,
layout_recipes=[name], thermal_via_field=True)``, kicad-cli DRC after a refill):

    ams1117   tab 2 = VOUT    0 vias, refused; DRC 0 errors, 4 unconnected
    tlv1117   tab 4 = VOUT    0 vias, refused; DRC 0 errors, 5 unconnected

After: ams1117 15 VOUT vias + a VOUT landing pour on B.Cu, tlv1117 64 + one,
DRC still 0 errors and the same unconnected count; tps61235 (3 variants)
byte-identical refusals.
"""
from __future__ import annotations

import json
import sys
import warnings
from pathlib import Path
from types import SimpleNamespace

import pytest
from silkroute.layout.authoring.recipes import thermal_own_net
from silkroute.layout.authoring.recipes.thermal_pad_net import classify_exposed_pad_net

from kicad_mcp import sexpr
from kicad_mcp.analysis.pdn_parse import _parse_pad_apertures
from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.recipes import bind_recipe, library_recipe
from kicad_mcp.cli import KiCadCli
from tests.conftest import seeded_footprints

sys.path.insert(0, str(Path(__file__).parent))
import test_thermal_field_nonground_pad_3523 as t3523


@pytest.fixture(scope="module", autouse=True)
def _catalog_teardown():
    with seeded_footprints("RWL0009A"):
        yield


def _bound(name):
    if name.startswith("tps61235"):
        import test_sw_inner_layer as tps61235
        tps61235._register()
        spec = tps61235._spec()
    else:
        spec = t3523._case(name)[0]
    circ = parse_spec(spec, strict=True)
    return bind_recipe(circ, library_recipe(name))[0]


# --- the classifier -----------------------------------------------------------

@pytest.mark.parametrize("name,pad,net,kind", [
    ("ams1117", "2", "VOUT", "dc_rail"),
    ("tlv1117", "4", "VOUT", "dc_rail"),
    ("tps61235", "2", "SW", "switch_node"),
    ("tps61235_2layer", "2", "SW", "switch_node"),
    ("tps61235_split", "2", "SW", "switch_node"),
])
def test_the_library_recipes_classify(name, pad, net, kind):
    """From signals the recipes already carry: ams1117/tlv1117 pour VOUT
    (``local_power_pours``); every tps61235 variant maps pad 2 to role SW —
    tps61235_split has no keepout and no pours, the pin_map role alone says it."""
    cls = classify_exposed_pad_net(_bound(name), pad, net)
    assert cls["kind"] == kind, cls


def test_tps61235_2layer_pours_vout_but_not_the_sw_bar():
    """tps61235_2layer lists VOUT and VIN in local_power_pours. Neither is SW,
    so no DC-rail signal fires for the bar; every switch signal does."""
    cls = classify_exposed_pad_net(_bound("tps61235_2layer"), "2", "SW")
    assert not [s for s in cls["signals"] if s.startswith("dc_rail")]
    assert any("keepout" in s for s in cls["signals"])
    assert any("net name SW" in s for s in cls["signals"])


def _fake_bound(**kw):
    base = {"recipe": SimpleNamespace(pin_map={}, wide_nets=[], companions=[]),
            "net_for_role": {}, "keepout_nets_all": [], "local_power_pour_nets": []}
    base.update(kw)
    return SimpleNamespace(**base)


def test_no_signal_is_unknown_and_says_why():
    cls = classify_exposed_pad_net(_fake_bound(), "9", "VDRV")
    assert cls["kind"] == "unknown"
    assert "nothing says whether VDRV" in cls["why"]


def test_signals_that_disagree_refuse():
    """A role the recipe pours, on a net named like a switch node: refused."""
    b = _fake_bound(local_power_pour_nets=["LX"], net_for_role={"VOUT": "LX"})
    cls = classify_exposed_pad_net(b, "9", "LX")
    assert cls["kind"] == "switch_node"
    assert "overrides" in cls["why"]


def test_a_keepout_aggressor_is_never_a_dc_rail_whatever_its_name():
    b = _fake_bound(local_power_pour_nets=["NODE"], keepout_nets_all=[("NODE", ["FB"])])
    assert classify_exposed_pad_net(b, "9", "NODE")["kind"] == "switch_node"


def test_a_bound_with_no_recipe_is_unknown():
    """The grader is sometimes handed a bare ``ic_ref`` holder: no recipe
    signal, so no DC-rail verdict (and the SR-3523 N/A stands)."""
    assert classify_exposed_pad_net(SimpleNamespace(ic_ref="U1"), "9", "VOUT")["kind"] \
        == "unknown"


# --- the grader ---------------------------------------------------------------

def _grade_dc(vias, zone_copper):
    from kicad_mcp.authoring.recipes.considerations_grader import _grade_thermal

    pads, circuit = t3523._fake("VOUT")
    for p in pads.values():
        for ap in p:
            ap.layers = ["F.Cu"]
    bound = _fake_bound(ic_ref="U1", recipe=SimpleNamespace(
        pin_map={"VOUT": "9"}, wide_nets=[], companions=[]),
        net_for_role={"VOUT": "VOUT"}, local_power_pour_nets=["VOUT"])
    checks = []
    lc = SimpleNamespace(rule=4, type="thermal", cite="p1", derived="",
                         weight=None, pad="9")
    _grade_thermal(SimpleNamespace(checks=checks), lc, bound, circuit, pads, vias,
                   True, SimpleNamespace(thermal_via_floor=3), lambda _lc: 1.0,
                   lambda *a, **k: pytest.fail(f"N/A on a DC rail: {a}"),
                   zone_copper=zone_copper)
    assert len(checks) == 1
    return checks[0]


_ON_PAD = [(4.0, -1.0), (4.0, 1.0), (6.0, -1.0), (6.0, 1.0)]
_SQUARE = [(3.0, -2.0), (7.0, -2.0), (7.0, 2.0), (3.0, 2.0)]


def test_the_grader_counts_own_net_vias_that_land():
    chk = _grade_dc({"VOUT": [*_ON_PAD, (20.0, 20.0)], "GND": [(1.0, 1.0)]},
                    {"VOUT": [("B.Cu", [_SQUARE])]})
    assert chk.applicable and chk.satisfied and chk.measured == 4, chk
    assert chk.nets == ["VOUT"]
    assert chk.detail == ("4 VOUT vias on U1's exposed pad (a DC rail) in VOUT "
                          "copper on B.Cu")


def test_the_grader_does_not_count_vias_with_nowhere_to_land():
    """No VOUT copper on another layer: the vias go nowhere, so they score 0
    (applicable — adding the landing copper fixes it)."""
    chk = _grade_dc({"VOUT": _ON_PAD}, {"GND": [("B.Cu", [_SQUARE])]})
    assert chk.applicable and not chk.satisfied and chk.measured == 0
    assert "4 more reach no VOUT copper on another layer" in chk.detail
    # copper on the pad's OWN layer is the pad, not a landing
    chk = _grade_dc({"VOUT": _ON_PAD}, {"VOUT": [("F.Cu", [_SQUARE])]})
    assert chk.measured == 0


# --- the generator's refusals -------------------------------------------------

def test_no_far_layer_is_refused():
    doc = sexpr.loads('(kicad_pcb (layers (0 "F.Cu" signal) (44 "Edge.Cuts" user)))')
    pads = {("U1", "9"): [SimpleNamespace(layers=["F.Cu"])]}
    layer, why = thermal_own_net.far_side_layer(doc, pads, "U1", "9")
    assert layer is None and "no B.Cu copper" in why


# --- built: ams1117 (SOT-223) and tlv1117 (DPAK) --------------------------------

@pytest.fixture(scope="module", params=["ams1117", "tlv1117"])
def built(request, tmp_path_factory):
    name = request.param
    root = tmp_path_factory.mktemp(name)
    # the board is what is under test: no schematic (the sch_gd search is
    # most of a build's wall time and does not reach the board)
    return SimpleNamespace(name=name, root=root,
                           base=t3523._build(name, root / "base", schematic=False),
                           flag=t3523._build(name, root / "flag", schematic=False,
                                             thermal_via_field=True))


def _vias(pcb):
    out = []
    for v in sexpr.find_all(sexpr.load(pcb), "via"):
        at = sexpr.first(v, "at")
        out.append(((float(at[1]), float(at[2])), sexpr.first(v, "net")))
    return out


def test_the_own_net_field_and_its_landing_are_laid(built):
    from silkroute.analysis.analysis.thermal_geometry import exposed_pad_extent

    res, pcb, _circ, _bound, pad, net = built.flag
    lr = res["layout_recipes"]
    assert "thermal_via_field_refused" not in lr
    [rec] = lr["thermal_via_field_own_net"]
    assert (rec["ic"], rec["pad"], rec["net"], rec["kind"]) == ("U1", pad, net, "dc_rail")
    assert rec["landing_layer"] == "B.Cu" and rec["landing_filled_mm2"] > 0
    assert lr["thermal_via_field_stamped"] == rec["vias"] >= 3
    assert not [w for w in res["warnings"] if "thermal via field" in str(w)]
    # every new via is on the pad, and the pad is VOUT
    base_vias = {xy for xy, _n in _vias(built.base[1])}
    new = [xy for xy, _n in _vias(pcb) if xy not in base_vias]
    assert len(new) == rec["vias"]
    x0, y0, x1, y1 = exposed_pad_extent(_parse_pad_apertures(sexpr.load(pcb)), "U1")
    assert all(x0 - 1e-6 <= x <= x1 + 1e-6 and y0 - 1e-6 <= y <= y1 + 1e-6
               for x, y in new)
    zones = thermal_own_net.zone_copper_by_net(sexpr.load(pcb))
    assert [ly for ly, _p in zones.get(net, [])] == ["B.Cu"]


def test_drc_is_clean_and_nothing_new_is_unconnected(built):
    cli = KiCadCli()

    def _read(pcb, tag):
        rep = cli.drc(pcb, report_path=built.root / f"{tag}.drc.json",
                      schematic_parity=False, refill_zones=True).report
        errs = sorted(v["type"] for v in rep.get("violations", [])
                      if v.get("severity") == "error")
        return errs, len(rep.get("unconnected_items", []) or [])
    base, flag = _read(built.base[1], "base"), _read(built.flag[1], "flag")
    assert flag[0] == [] == base[0]
    assert flag[1] == base[1]


def test_every_field_via_lands_in_the_refilled_pour(built, tmp_path):
    """The pour is not just drawn: refilled by KiCad, its copper on B.Cu
    holds every via the field laid."""
    import shutil

    _res, pcb, _circ, _bound, _pad, net = built.flag
    probe = tmp_path / pcb.parent.name
    shutil.copytree(pcb.parent, probe)
    board = probe / pcb.name
    KiCadCli().refill_zones(board)
    polys = thermal_own_net.filled_polygons(sexpr.load(board), net, "B.Cu")
    base_vias = {xy for xy, _n in _vias(built.base[1])}
    new = [xy for xy, _n in _vias(board) if xy not in base_vias]
    assert new and polys
    assert all(thermal_own_net.landed(xy, [("B.Cu", polys)], {"F.Cu"}) for xy in new)


def test_a_build_that_did_not_ask_gets_no_copper(built):
    res, pcb = built.base[0], built.base[1]
    assert "thermal_via_field_own_net" not in res["layout_recipes"]
    zones = thermal_own_net.zone_copper_by_net(sexpr.load(pcb))
    assert built.flag[5] not in zones


def test_the_grader_counts_the_built_field(built):
    from kicad_mcp.authoring.recipes.considerations_grader import (
        score_layout_considerations,
    )

    res, pcb, circ, bound, _pad, net = built.flag
    if built.name == "tlv1117":   # its recipe carries a thermal rule (rule 4)
        score = score_layout_considerations(pcb, bound, circ)
        [chk] = [c for c in score.checks if c.type == "thermal"]
    else:                         # ams1117's recipe has none: grade one
        chk = _grade_built(pcb, circ, bound)
    n = res["layout_recipes"]["thermal_via_field_stamped"]
    assert chk.applicable and chk.satisfied, chk
    assert chk.measured == n and chk.nets == [net]


def _grade_built(pcb, circ, bound):
    from kicad_mcp.authoring.recipes.considerations_grader import _grade_thermal
    from kicad_mcp.authoring.recipes.grader import _parse_vias_by_net

    checks = []
    lc = SimpleNamespace(rule=9, type="thermal", cite="", derived="", weight=None,
                         pad=None)
    doc = sexpr.load(pcb)
    _grade_thermal(SimpleNamespace(checks=checks), lc, bound, circ,
                   _parse_pad_apertures(doc), _parse_vias_by_net(pcb.read_text()),
                   True, SimpleNamespace(thermal_via_floor=3), lambda _lc: 1.0,
                   lambda *a, **k: pytest.fail(f"N/A: {a}"),
                   zone_copper=thermal_own_net.zone_copper_by_net(doc))
    return checks[0]


def test_no_room_for_the_landing_refuses_the_whole_field(tmp_path, monkeypatch):
    """When the landing copper cannot reach the vias the field is refused —
    no dangling vias, no token pour — and the reason says so."""
    monkeypatch.setattr(thermal_own_net, "_landed",
                        lambda *a, **k: ([], 0.0))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        res = build_project(json.loads(json.dumps(t3523._case("ams1117")[0])),
                            tmp_path / "p", project_name="t", place_board=True,
                            layout_recipes=["ams1117"], thermal_via_field=True)
    lr = res["layout_recipes"]
    assert lr["thermal_via_field_stamped"] == 0
    assert "thermal_via_field_own_net" not in lr
    [rec] = lr["thermal_via_field_refused"]
    assert rec["kind"] == "dc_rail" and rec["own_net"] is False
    assert "no room for the landing copper" in rec["reason"]
    assert [w for w in res["warnings"] if "no room for the landing copper" in str(w)]
    zones = thermal_own_net.zone_copper_by_net(sexpr.load(Path(res["files"]["pcb"])))
    assert "VOUT" not in zones
