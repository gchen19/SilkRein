"""#142 — typed routing intent, its three compilers, and ``route_with_intent``.

Nothing here needs KiCad, Freerouting or Java. The DSN compiler runs against
the committed real KiCad export (``datasets/dsn_si_reference``); the router is
faked at ``route_fn`` (and at the orchestrator's DSN export) so the tool's
plumbing — staging, the export-time DSN hook, ``intent_ignored`` per arm, the
error path — is exercised without a route. One test compares our KRT fold
with KRT's own ``add_plan_source`` and skips where the KRT checkout is absent.
Whether an intent changes a real route is the bench's question (#141), not
this file's.
"""
from __future__ import annotations

import json
import os
import sys
import types
from pathlib import Path

import pytest
from silkrein.route import intent_dsn as idsn
from silkrein.route.intent import RoutingIntent, intent_from_dict, validate_intent
from silkrein.route.intent_dsn import (
    apply_active_intent_dsn,
    compile_intent_dsn,
    intent_dsn_active,
    read_intent_dsn,
)
from silkrein.route.intent_kicad_pro import compile_intent_kicad_pro, read_intent_kicad_pro
from silkrein.route.intent_krt import (
    KrtRegion,
    add_intent_source,
    cell_cost,
    compile_intent_krt,
    krt_intent_from_dict,
    rasterize,
)
from silkrein.route.intent_route import engine_arms, route_with_intent

from tests.conftest import require_krt

HERE = Path(__file__).resolve().parent
DSN = (HERE / "datasets/dsn_si_reference/real_kicad_export.dsn").read_text()
WIRING = """  (wiring
    (wire (path F.Cu 250  2000 -3000  12500 -4500)(net GND)(type protect))
    (wire (path F.Cu 250  12500 -4500  25000 -4500)(net VDD))
    (via "Via[0-1]_600:300_um" 13000 -5000 (net GND))
  )"""
DSN_WIRED = DSN.replace("  (wiring\n  )", WIRING)

FULL = {
    "net_classes": [{
        "name": "pwr", "nets": ["VBUS", "3V3"], "track_width_mm": 0.5,
        "clearance_mm": 0.2, "via_diameter_mm": 0.8, "via_drill_mm": 0.4,
        "preferred_layers": ["F.Cu"], "restrict_layers": True, "priority": 3},
        {"name": "sig", "patterns": ["V*D"], "clearance_mm": 0.25}],
    "diff_pairs": [{"p": "GP", "n": "LEDK", "name": "led", "width_mm": 0.3, "gap_mm": 0.15}],
    "length_match": [{"name": "g", "nets": ["GP", "LEDK"], "tolerance_mm": 1.0}],
    "corridors": [{"name": "c1", "layer": "F.Cu", "nets": ["SW"], "cost": 0.5,
                   "polygon_mm": [[0, 0], [1, 0], [1, 1], [0, 1]]}],
    "keepouts": [
        {"name": "k1", "layer": "*", "hard": True,
         "polygon_mm": [[10, 10], [12, 10], [12, 12], [10, 12]]},
        {"name": "k2", "layer": "B.Cu", "nets": ["GND"],
         "polygon_mm": [[1, 1], [2, 1], [2, 2]]}],
    "net_order": ["SW", "VDD"],
    "objective": {"vias": 2.0, "length": 1.0, "bends": 1.5},
    "protected_nets": ["GND"],
}


def _intent(d=None) -> RoutingIntent:
    it, errors = validate_intent(FULL if d is None else d)
    assert errors == [], errors
    return it


def _fields(entries) -> set[str]:
    return {e["field"] for e in entries}


# --- schema ------------------------------------------------------------------

def test_full_intent_validates_to_typed_objects():
    it = _intent()
    assert it.net_classes[0].track_width_mm == 0.5
    assert it.net_classes[0].preferred_layers == ("F.Cu",)
    assert it.keepouts[0].polygon_mm[1] == (12.0, 10.0)
    assert it.objective.bends == 1.5
    assert it.corridors[0].soft_cost == 0.5 and it.keepouts[1].soft_cost == 1.0


def test_empty_intent_is_valid_and_empty():
    it = _intent({})
    assert it == RoutingIntent() and it.is_empty()


@pytest.mark.parametrize(("mutate", "path", "code"), [
    (lambda d: d.update(colour="red"), "colour", "unknown_field"),
    (lambda d: d["net_classes"][0].update(width=1), "net_classes[0].width", "unknown_field"),
    (lambda d: d["net_classes"][0].update(track_width_mm=-1),
     "net_classes[0].track_width_mm", "not_positive"),
    (lambda d: d["net_classes"][0].update(track_width_mm="wide"),
     "net_classes[0].track_width_mm", "not_a_number"),
    (lambda d: d["net_classes"][0].pop("via_drill_mm"),
     "net_classes[0].via_diameter_mm", "via_incomplete"),
    (lambda d: d["net_classes"][0].update(via_drill_mm=0.9),
     "net_classes[0].via_drill_mm", "via_drill_too_big"),
    (lambda d: d["net_classes"][0].update(preferred_layers=["Top"]),
     "net_classes[0].preferred_layers[0]", "bad_layer"),
    (lambda d: d["net_classes"][1].update(patterns=[]), "net_classes[1].nets", "empty_class"),
    (lambda d: d["net_classes"][1].update(name="pwr"), "net_classes[1]", "duplicate"),
    (lambda d: d["net_classes"][1].update(nets=["VBUS"]),
     "net_classes[1].nets[0]", "net_in_two_classes"),
    (lambda d: d["net_classes"][1].update(restrict_layers=True),
     "net_classes[1].restrict_layers", "restrict_without_layers"),
    (lambda d: d["diff_pairs"][0].update(n="GP"), "diff_pairs[0].n", "same_net"),
    (lambda d: d["diff_pairs"][0].pop("p"), "diff_pairs[0].p", "required"),
    (lambda d: d["length_match"][0].pop("tolerance_mm"),
     "length_match[0].tolerance_mm", "no_constraint"),
    (lambda d: d["corridors"][0].update(nets=[]), "corridors[0].nets", "required"),
    (lambda d: d["corridors"][0].update(polygon_mm=[[0, 0], [1, 1]]),
     "corridors[0].polygon_mm", "bad_polygon"),
    (lambda d: d["corridors"][0].update(polygon_mm=[[0, 0], [1, 1], [2, 2]]),
     "corridors[0].polygon_mm", "zero_area"),
    (lambda d: d["keepouts"][0].update(cost=2.0), "keepouts[0].cost", "cost_on_hard"),
    (lambda d: d["keepouts"][0].update(layer="Edge.Cuts"), "keepouts[0].layer[0]", "bad_layer"),
    (lambda d: d.update(net_order=["SW", "SW"]), "net_order[1]", "duplicate"),
    (lambda d: d["objective"].update(vias=-1), "objective.vias", "not_positive"),
    (lambda d: d.update(version=2), "version", "bad_version"),
    (lambda d: d.update(protected_nets="GND"), "protected_nets", "not_a_list"),
])
def test_bad_intent_returns_structured_errors(mutate, path, code):
    d = json.loads(json.dumps(FULL))
    mutate(d)
    it, errors = validate_intent(d)
    assert it is None
    assert {"path": path, "code": code} in [{"path": e["path"], "code": e["code"]}
                                            for e in errors], errors
    assert all(set(e) == {"path", "code", "message"} for e in errors)


def test_bad_json_and_non_object_never_raise():
    assert validate_intent("{nope")[1][0]["code"] == "bad_json"
    assert validate_intent([1, 2])[1][0]["code"] == "not_an_object"
    with pytest.raises(ValueError, match="unknown_field"):
        intent_from_dict({"x": 1})


def test_json_round_trip():
    it = _intent()
    again, errors = validate_intent(it.to_json())
    assert errors == [] and again == it
    assert json.loads(it.to_json()) == it.to_dict()
    assert validate_intent(json.dumps(it.to_dict()))[0] == it


# --- DSN compiler --------------------------------------------------------------

def test_dsn_round_trip_classes_vias_keepouts():
    it = _intent()
    compiled, ign = compile_intent_dsn(it, DSN)
    back = read_intent_dsn(compiled.text)
    assert compiled.text.count("(") == compiled.text.count(")")
    pwr = back["classes"]["intent_pwr"]
    assert pwr == {"nets": ["VBUS", "3V3"], "width_mm": 0.5, "clearance_mm": 0.2,
                   "use_via": "Via[0-1]_800:400_um", "use_layer": ["F.Cu"]}
    # an unset width keeps what the nets had (the board default, 0.2 mm)
    assert back["classes"]["intent_sig"] == {
        "nets": ["VDD"], "width_mm": 0.2, "clearance_mm": 0.25,
        "use_via": "Via[0-1]_600:300_um", "use_layer": []}
    assert back["classes"]["intent_dp_led"]["nets"] == ["GP", "LEDK"]
    assert back["classes"]["intent_dp_led"]["width_mm"] == 0.3
    assert "Via[0-1]_800:400_um" in back["vias"]
    assert back["padstacks"]["Via[0-1]_800:400_um"] == 0.8
    square = [(10.0, 10.0), (12.0, 10.0), (12.0, 12.0), (10.0, 12.0)]
    assert back["keepouts"] == {"k1": {"F.Cu": square, "B.Cu": square}}
    # each net in exactly one class: stripped from kicad_default
    default_line = next(ln for ln in compiled.text.splitlines() if "(class kicad_default" in ln)
    assert default_line.split()[2:] == ["GND", "SW"]
    assert compiled.applied["classes"].keys() == back["classes"].keys()
    assert _fields(ign) == {"net_classes[0].priority", "diff_pairs[0].gap_mm",
                            "length_match[0]", "corridors[0]", "net_order", "objective",
                            "keepouts[1]"}
    assert all(e["target"] == "freerouting_dsn" and e["reason"] for e in ign)


def test_dsn_protected_nets_become_fixed_wiring():
    it = _intent({"protected_nets": ["GND", "SW"]})
    compiled, ign = compile_intent_dsn(it, DSN_WIRED)
    assert read_intent_dsn(compiled.text)["fixed_nets"] == ["GND"]
    assert compiled.applied["protected_fixed"] == ["GND"]
    assert compiled.applied["protected_unrouted"] == ["SW"]
    assert "(net VDD))" in compiled.text            # an unprotected wire is left alone
    assert ign == []


def test_dsn_empty_intent_is_byte_identical_and_unknown_nets_are_named():
    assert compile_intent_dsn(RoutingIntent(), DSN)[0].text == DSN
    it = _intent({"net_classes": [{"name": "x", "nets": ["NOPE"], "track_width_mm": 0.3}],
                  "keepouts": [{"name": "k", "layer": "In1.Cu", "hard": True,
                                "polygon_mm": [[0, 0], [1, 0], [1, 1]]}]})
    compiled, ign = compile_intent_dsn(it, DSN)
    assert compiled.text == DSN
    assert _fields(ign) == {"net_classes[0].nets[0]", "net_classes[0]", "keepouts[0]"}


def test_dsn_soft_preferred_layers_are_ignored_not_restricted():
    it = _intent({"net_classes": [{"name": "x", "nets": ["SW"], "preferred_layers": ["B.Cu"]}]})
    compiled, ign = compile_intent_dsn(it, DSN)
    assert read_intent_dsn(compiled.text)["classes"]["intent_x"]["use_layer"] == []
    assert _fields(ign) == {"net_classes[0].preferred_layers"}


# --- .kicad_pro compiler -------------------------------------------------------

PRO = {"net_settings": {
    "classes": [
        {"name": "Default", "clearance": 0.15, "track_width": 0.2, "via_diameter": 0.6,
         "via_drill": 0.3, "priority": 2147483647, "wire_width": 6},
        {"name": "Power", "clearance": 0.2, "track_width": 0.4, "priority": 0}],
    "netclass_patterns": [{"pattern": "VBUS", "netclass": "Power"}],
    "netclass_assignments": None}}


def test_kicad_pro_round_trip():
    it = _intent()
    before = json.dumps(PRO, sort_keys=True)
    compiled, ign = compile_intent_kicad_pro(it, PRO)
    assert json.dumps(PRO, sort_keys=True) == before        # input not mutated
    back = read_intent_kicad_pro(compiled.pro, ["pwr", "sig", "dp_led", "Power"])
    assert back["classes"]["pwr"] == {"track_width": 0.5, "clearance": 0.2,
                                      "via_diameter": 0.8, "via_drill": 0.4}
    # unset fields are filled from the base class (Default here), never left out
    assert back["classes"]["sig"] == {"clearance": 0.25, "track_width": 0.2,
                                      "via_diameter": 0.6, "via_drill": 0.3}
    assert back["classes"]["dp_led"] == {"track_width": 0.3, "diff_pair_width": 0.3,
                                         "diff_pair_gap": 0.15, "clearance": 0.15,
                                         "via_diameter": 0.6, "via_drill": 0.3}
    assert back["members"]["pwr"] == ["VBUS", "3V3"]
    assert back["members"]["sig"] == ["V*D"]
    assert back["members"]["dp_led"] == ["GP", "LEDK"]
    assert "Power" not in back["members"]                   # exact VBUS→Power replaced
    assert compiled.applied["replaced_patterns"] == [{"pattern": "VBUS", "netclass": "Power"}]
    prio = {c["name"]: c["priority"] for c in compiled.pro["net_settings"]["classes"]}
    # intent classes outrank the board's own; Default stays last
    assert prio == {"Default": 2147483647, "Power": 3, "pwr": 0, "sig": 1, "dp_led": 2}
    new = next(c for c in compiled.pro["net_settings"]["classes"] if c["name"] == "pwr")
    assert new["wire_width"] == 6                            # cosmetics from Default
    assert _fields(ign) == {"net_classes[0].priority", "net_classes[0].preferred_layers",
                            "length_match[0]", "corridors[0]", "keepouts[0]",
                            "keepouts[1]", "net_order", "protected_nets", "objective"}


@pytest.mark.parametrize(("reader", "dp_ignored"), [
    ("freerouting", True), ("trouting", True), ("krt", True), ("kicad", False)])
def test_kicad_pro_ignored_depends_on_the_reader(reader, dp_ignored):
    _, ign = compile_intent_kicad_pro(_intent(), PRO, reader=reader)
    dp = [e for e in ign if e["field"] == "diff_pairs[0]"]
    assert bool(dp) is dp_ignored
    if dp:
        assert dp[0]["target"] == f"kicad_pro:{reader}"


def test_kicad_pro_beats_a_board_that_names_every_net_under_default():
    # KiCad 5 boards converted by KiCad 10 assign every net to Default by an
    # exact pattern. Measured with KiCad 10: a net matching both Default and an
    # intent class, or a partial intent class, resolves to Default's width.
    pro = {"net_settings": {
        "classes": [{"name": "Default", "clearance": 0.254, "track_width": 0.3,
                     "via_diameter": 0.889, "via_drill": 0.635, "priority": -1}],
        "netclass_patterns": [{"netclass": "Default", "pattern": "SIG"},
                              {"netclass": "Default", "pattern": "GND"}]}}
    it = _intent({"net_classes": [{"name": "wide", "nets": ["SIG"], "track_width_mm": 0.5}]})
    compiled, _ = compile_intent_kicad_pro(it, pro)
    ns = compiled.pro["net_settings"]
    assert ns["netclass_patterns"] == [{"netclass": "Default", "pattern": "GND"},
                                       {"netclass": "wide", "pattern": "SIG"}]
    wide = next(c for c in ns["classes"] if c["name"] == "wide")
    assert {k: wide[k] for k in ("track_width", "clearance", "via_diameter", "via_drill")} == {
        "track_width": 0.5, "clearance": 0.254, "via_diameter": 0.889, "via_drill": 0.635}
    assert wide["priority"] == 0


def test_kicad_pro_fills_unset_fields_from_the_class_the_nets_had():
    it = _intent({"net_classes": [{"name": "c", "nets": ["VBUS"], "clearance_mm": 0.3}]})
    compiled, _ = compile_intent_kicad_pro(it, PRO)
    c = next(c for c in compiled.pro["net_settings"]["classes"] if c["name"] == "c")
    assert (c["track_width"], c["clearance"]) == (0.4, 0.3)     # Power's width kept


def test_kicad_pro_unknown_board_net_is_named():
    it = _intent({"net_classes": [{"name": "x", "nets": ["NOPE"], "clearance_mm": 0.3}]})
    _, ign = compile_intent_kicad_pro(it, PRO, board_nets=["VBUS"])
    assert _fields(ign) == {"net_classes[0].nets[0]"}


# --- KRT soft-cost compiler ----------------------------------------------------

def test_krt_round_trip_and_fields():
    compiled, ign = compile_intent_krt(_intent(), board_nets=["SW", "VDD", "VBUS", "3V3",
                                                               "GND", "GP", "LEDK"])
    again = krt_intent_from_dict(json.loads(json.dumps(compiled.to_dict())))
    assert again.to_dict() == compiled.to_dict()
    assert again.regions == compiled.regions
    c1, k2 = compiled.regions
    assert (c1.kind, c1.owners, c1.cost_mm, c1.applies_to) == ("corridor", ("SW",), 0.5, None)
    assert (k2.kind, k2.owners, k2.applies_to, k2.cost_mm) == ("keepout", (), ("GND",), 1.0)
    assert compiled.net_order == ["SW", "VDD", "VBUS", "3V3"]   # hint, then priority classes
    assert compiled.via_cost == 150                              # 75 x vias / length
    assert compiled.turn_cost == 1500                            # 1000 x bends / length
    assert _fields(ign) == {"keepouts[0]",
                            "net_classes[0].preferred_layers", "length_match[0]",
                            "protected_nets"}
    assert set(compiled.applied) == {"corridors[0]", "keepouts[1]", "net_order",
                                     "net_classes[0].priority", "objective.vias",
                                     "objective.length", "objective.bends"}


def test_krt_rasterize_and_fold():
    compiled, _ = compile_intent_krt(_intent())
    layer_index = {"F.Cu": 0, "B.Cu": 1}
    rows = {i: rasterize(r, grid_step_mm=0.5, layer_index=layer_index)
            for i, r in enumerate(compiled.regions)}
    # the 1 mm corridor square on a 0.5 mm grid: centres x, y in {0, 0.5} (edge rule)
    assert sorted((g[1], g[2]) for g in rows[0]) == [(0, 0), (0, 1), (1, 0), (1, 1)]
    assert {g[0] for g in rows[0]} == {0} and {g[3] for g in rows[0]} == {cell_cost(0.5)}
    assert cell_cost(0.5) == 5000
    # owner exemption, keep-out scope
    assert add_intent_source(None, compiled, rows, "SW") is None
    assert set(add_intent_source({}, compiled, rows, "VDD")) == {("intent", 0)}
    assert set(add_intent_source({7: "ghost"}, compiled, rows, "GND")) == {
        7, ("intent", 0), ("intent", 1)}
    star = KrtRegion(name="s", kind="keepout", layers=("*",),
                     polygon_mm=((0, 0), (1, 0), (1, 1), (0, 1)), cost_mm=1.0)
    assert {g[0] for g in rasterize(star, grid_step_mm=0.5, layer_index=layer_index)} == {0, 1}


def _krt_py_router() -> Path | None:
    roots = [os.environ.get("KICAD_ROUTING_TOOLS_DIR"),
             str(HERE.parents[1] / "references/KiCadRoutingTools")]
    for r in roots:
        if r and (Path(r) / "py_router/intent_costs.py").is_file():
            return Path(r) / "py_router"
    return None


@pytest.mark.krt
def test_our_fold_charges_the_nets_krts_own_fold_charges(tmp_path):
    """Region for region, for every net, against the ``intent_costs`` of the KRT in use."""
    require_krt()
    root = _krt_py_router()
    assert root is not None
    pytest.importorskip("numpy")
    sys.path.insert(0, str(root))
    try:
        intent_costs = pytest.importorskip("intent_costs")
    finally:
        sys.path.remove(str(root))
    compiled, _ = compile_intent_krt(_intent())
    assert {r.kind for r in compiled.regions} == {"corridor", "keepout"}
    names = ["SW", "VDD", "GND", "VBUS", "3V3"]
    path = tmp_path / "costs.json"
    path.write_text(json.dumps({"regions": compiled.to_dict()["regions"]}))
    pcb = types.SimpleNamespace(nets={i: types.SimpleNamespace(name=n)
                                      for i, n in enumerate(names, 1)})
    rows = {i: ["row"] for i in range(len(compiled.regions))}
    try:
        assert intent_costs.load(path, pcb, verbose=False) == len(compiled.regions)
        for nid, net in enumerate(names, 1):
            theirs = {("intent", i) for i, r in enumerate(intent_costs._REGIONS)
                      if intent_costs.charges(r, nid)}
            assert set(add_intent_source({}, compiled, rows, net) or {}) == theirs, net
    finally:
        intent_costs.clear()


# --- route_with_intent: staging, the DSN hook, intent_ignored per engine --------

def _board(tmp_path: Path) -> Path:
    pcb = tmp_path / "b.kicad_pcb"
    nets = ["", "VBUS", "SW", "3V3", "VDD", "GP", "LEDK", "GND"]
    pcb.write_text("(kicad_pcb (version 20241229)\n"
                   + "".join(f'  (net {i} "{n}")\n' for i, n in enumerate(nets)) + ")\n")
    pcb.with_suffix(".kicad_pro").write_text(json.dumps(PRO))
    return pcb


def _fake_route(calls: list, tmp_path: Path):
    def route_fn(pcb, *, out_pcb, engine, best_arms, **kw):
        # what the orchestrator does at Freerouting's export: write the DSN,
        # then apply the active intent (a no-op outside route_with_intent)
        dsn = tmp_path / f"export{len(calls)}.dsn"
        dsn.write_text(DSN)
        hooked = apply_active_intent_dsn(dsn)
        calls.append({"pcb": pcb, "out_pcb": out_pcb, "engine": engine, "kw": kw,
                      "pro": json.loads(Path(pcb).with_suffix(".kicad_pro").read_text()),
                      "hooked": hooked is not None, "dsn": dsn.read_text()})
        return {"ok": True, "pcb_out": out_pcb, "unconnected_after": 0,
                "drc_errors_by_type": {}}
    return route_fn


def test_route_with_intent_freerouting(tmp_path):
    pcb = _board(tmp_path)
    original = pcb.read_text(), pcb.with_suffix(".kicad_pro").read_text()
    calls: list = []
    res = route_with_intent(str(pcb), FULL, route_fn=_fake_route(calls, tmp_path),
                            engine="freerouting", timeout_s=5)
    assert (pcb.read_text(), pcb.with_suffix(".kicad_pro").read_text()) == original
    (call,) = calls
    assert call["engine"] == "freerouting" and call["kw"] == {"timeout_s": 5}
    assert Path(call["pcb"]).parent.name == "b.routed.intent_input"
    assert call["out_pcb"] == str(tmp_path / "b.routed.kicad_pcb")
    assert any(c["name"] == "pwr" for c in call["pro"]["net_settings"]["classes"])
    assert call["hooked"] and "(class intent_pwr VBUS 3V3" in call["dsn"]
    assert res["ok"] and res["intent_arms"] == ["freerouting"]
    assert "pwr" in res["intent_applied"]["kicad_pro"]["classes"]
    (dsn_applied,) = res["intent_applied"]["freerouting_dsn"]
    assert dsn_applied["read_back"]["intent_pwr"]["width_mm"] == 0.5
    ign = res["intent_ignored"]
    assert all(e["arm"] == "freerouting" for e in ign)
    # what NEITHER the .kicad_pro nor the DSN carries is listed …
    assert {"corridors[0]", "length_match[0]", "net_order", "objective.bends",
            "keepouts[1]"} <= _fields(ign)
    assert "objective" not in _fields(ign)          # #143: the via price reaches its command line
    # … and what the DSN applies is not, though the .kicad_pro cannot say it
    assert not {"keepouts[0]", "protected_nets"} & _fields(ign)
    assert "net_classes[0].preferred_layers" not in _fields(ign)    # use_layer landed


def test_route_with_intent_krt_no_longer_lists_its_soft_costs(tmp_path):
    """#220: the krt arm consumes corridors, soft keep-outs and the net order;
    only what a soft cost cannot say stays in intent_ignored."""
    pcb = _board(tmp_path)
    calls: list = []
    res = route_with_intent(str(pcb), FULL, route_fn=_fake_route(calls, tmp_path),
                            engine="krt", out_pcb=str(tmp_path / "o" / "r.kicad_pcb"))
    assert not calls[0]["hooked"]                    # no Freerouting arm, no DSN hook
    assert res["intent_arms"] == ["krt"] and "freerouting_dsn" not in res["intent_applied"]
    ign = {e["field"]: e for e in res["intent_ignored"] if e["target"] == "krt"}
    assert not {"corridors[0]", "keepouts[1]", "net_order"} & set(ign)
    assert "keepouts[0]" in ign and "protected_nets" in ign    # hard / rip-protect
    assert res["intent_applied"]["krt"] == []        # the fake route ran no route.py
    assert res["intent_compiled"]["krt"]["regions"][0]["name"] == "c1"
    assert "net_classes[0].track_width_mm" not in _fields(res["intent_ignored"])


def test_route_with_intent_trouting_and_best(tmp_path):
    pcb = _board(tmp_path)
    res = route_with_intent(str(pcb), FULL, route_fn=_fake_route([], tmp_path),
                            engine="trouting")
    tr = res["intent_ignored"]
    assert {e["arm"] for e in tr} == {"trouting"}
    assert {"diff_pairs[0]", "keepouts[0]", "protected_nets", "corridors[0]"} <= _fields(tr)
    calls: list = []
    res = route_with_intent(str(pcb), FULL, route_fn=_fake_route(calls, tmp_path),
                            engine="best")
    assert res["intent_arms"] == ["freerouting", "krt", "trouting"]
    assert calls[0]["hooked"]
    assert {e["arm"] for e in res["intent_ignored"]} == {"freerouting", "krt", "trouting"}


def test_route_with_intent_unknown_engine_says_so(tmp_path):
    res = route_with_intent(str(_board(tmp_path)), FULL,
                            route_fn=_fake_route([], tmp_path), engine="topola")
    assert res["intent_ignored"] == [{"field": "*", "target": "topola", "arm": "topola",
                                      "reason": res["intent_ignored"][0]["reason"]}]


def test_engine_arms():
    assert engine_arms("krt_then_fr") == ["krt", "freerouting"]
    assert engine_arms("trouting_then_krt") == ["trouting", "krt"]
    assert engine_arms("best", ["freerouting", "krt_then_fr"]) == ["freerouting", "krt"]


def test_dsn_hook_is_inert_outside_and_reset_after(tmp_path):
    dsn = tmp_path / "x.dsn"
    dsn.write_text(DSN)
    assert apply_active_intent_dsn(dsn) is None and dsn.read_text() == DSN
    with intent_dsn_active(_intent()) as log:
        apply_active_intent_dsn(dsn)
    assert len(log) == 1 and apply_active_intent_dsn(dsn) is None
    assert idsn._ACTIVE.get() is None


def test_orchestrator_export_applies_the_active_intent(tmp_path, monkeypatch):
    """The hook sits in the real export step: patch only the pcbnew export."""
    from silkrein.route.autorouter import dsn as _dsn
    from silkrein.route.autorouter import orchestrator

    def fake_export(pcb, out):
        Path(out).write_text(DSN)
        return {"ok": True}
    monkeypatch.setattr(_dsn, "export_dsn", fake_export)
    run = types.SimpleNamespace(
        pcb=tmp_path / "b.kicad_pcb", backend=types.SimpleNamespace(name="fr"),
        si_crosstalk_rules=None, si_keepout_areas=None, board_edge_clearance_mm=0,
        si_impedance_widths=None, isolation_rules=None, board_keepouts=None,
        fixed_wires=None, fixed_vias=None, hole_clearance_um=250.0, hole_to_hole_um=0,
        hole_guards=[], edge_keepout_info={}, workdir=tmp_path,
        allow_plane_layer_routing=True, plane_info=None)
    with intent_dsn_active(_intent()) as log:
        dsn_path, _ = orchestrator._AutoroutePass._export_pad_augment(run, 0.0, "a.dsn")
    assert len(log) == 1
    assert "(class intent_pwr VBUS 3V3" in Path(dsn_path).read_text()


# --- the MCP tool's error path -------------------------------------------------

def test_tool_invalid_intent_returns_errors_and_routes_nothing(tmp_path, monkeypatch):
    from silkrein.server.tools import routing

    def boom(*a, **k):
        pytest.fail("routed on an invalid intent")
    monkeypatch.setattr(routing, "autoroute", boom)
    pcb = _board(tmp_path)
    for bad in ({"net_classes": [{"name": "x"}]}, "{not json", {"zzz": 1}):
        res = routing.route_with_intent(str(pcb), bad)
        assert res["ok"] is False and res["error"] == "invalid_intent"
        assert res["errors"] and all({"path", "code", "message"} <= set(e)
                                     for e in res["errors"])
        assert res["drc_clean"] is False and res["intent_ignored"] == []
    assert not (tmp_path / "b.routed.intent_input").exists()
    res = routing.route_with_intent(str(tmp_path / "missing.kicad_pcb"), {})
    assert res["error"] == "no_such_board"


def test_tool_valid_intent_reaches_autoroute(tmp_path, monkeypatch):
    from silkrein.server.tools import routing
    calls: list = []
    monkeypatch.setattr(routing, "autoroute", _fake_route(calls, tmp_path))
    res = routing.route_with_intent(str(_board(tmp_path)), json.dumps(FULL),
                                    engine="freerouting", timeout_s=7.0)
    assert calls and calls[0]["kw"]["timeout_s"] == 7.0
    assert res["drc_clean"] is True and res["intent_applied"]["kicad_pro"]
