"""SR-1895 — no emitted net class may sit below the fab floor it is emitted for.

``DiffPair_USB`` / ``DiffPair`` shipped a 0.45/0.20 mm via beside a
``min_through_hole_diameter`` of 0.30 mm in the same ``.kicad_pro``. pcbnew
exported the class via into the DSN, Freerouting laid it on the pair, and
every routed USB board failed ``drill_out_of_range`` against its own rule.

Route-free on purpose: the contradiction is in the emitted project file, so
that is where it is asserted — every class, under every fab profile.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp.analysis.layout_rules_classes import (
    DIFF_PAIR_CLASS,
    DIFF_PAIR_USB_CLASS,
    GROUND_CLASS,
    HIGH_CURRENT_POWER_CLASS,
    POWER_CLASS,
    NetClassFloors,
    _current_driven_class,
    clamp_netclass_to_floors,
    default_class_template,
    netclass_clamp_warnings,
)
from kicad_mcp.analysis.layout_rules_derive import LayoutRulesPatch
from kicad_mcp.analysis.layout_rules_output import apply_layout_rules_to_pro
from kicad_mcp.authoring import build_project, parse_spec
from kicad_mcp.authoring.board_spec import FAB_PROFILES
from kicad_mcp.authoring.net_settings import _board_net_settings

EPS = 1e-9

# One net per class the emitter can produce: HighCurrent_Power, Power, Ground,
# DiffPair_USB, DiffPair, a current-driven Current_<w>, and a plain signal.
SPEC = {
    "parts": [
        {"ref": "U1", "value": "MCU", "footprint": "SOIC-8", "at_mm": [100, 50]},
        {"ref": "J1", "value": "USB", "footprint": "SOIC-8", "at_mm": [120, 50]},
        {"ref": "R1", "value": "10k", "footprint": "0603", "at_mm": [110, 60]},
        {"ref": "R2", "value": "10k", "footprint": "0603", "at_mm": [114, 60]},
    ],
    "nets": [
        {"name": "+5V",    "nodes": [["U1", "1"], ["J1", "1"]]},
        {"name": "+3V3",   "nodes": [["U1", "2"], ["J1", "2"]]},
        {"name": "GND",    "nodes": [["U1", "3"], ["J1", "3"]]},
        {"name": "USB_DP", "nodes": [["U1", "4"], ["J1", "4"]]},
        {"name": "USB_DM", "nodes": [["U1", "5"], ["J1", "5"]]},
        {"name": "LVDS_P", "nodes": [["U1", "6"], ["J1", "6"]]},
        {"name": "LVDS_N", "nodes": [["U1", "7"], ["J1", "7"]]},
        {"name": "MOTOR",  "nodes": [["U1", "8"], ["J1", "8"]], "current_a": 3.0},
        {"name": "SDA",    "nodes": [["R1", "1"], ["R2", "1"]]},
    ],
}


def _circuit(profile_key: str):
    layers = FAB_PROFILES[profile_key].supported_layers[0]
    return parse_spec({**SPEC, "board": {
        "layers": layers, "size_mm": [40, 30], "fab_profile": profile_key}})


def _settings(profile_key: str, clamps: list | None = None) -> dict:
    return _board_net_settings(
        _circuit(profile_key), width_overrides={"+3V3": None},
        signal_taxonomy=True, clamps_out=clamps)


def _below_floor(cls: dict, profile) -> list[str]:
    """Every way ``cls`` undercuts ``profile`` — empty means fab-legal."""
    bad: list[str] = []

    def need(label: str, have: float, floor: float) -> None:
        if have < floor - EPS:
            bad.append(f"{cls['name']}: {label} {have:g} < {floor:g}")

    need("track_width", cls["track_width"], profile.min_track_width_mm)
    need("clearance", cls["clearance"], profile.min_clearance_mm)
    need("via_diameter", cls["via_diameter"], profile.min_via_diameter_mm)
    need("via_drill", cls["via_drill"],
         max(profile.min_via_drill_mm, profile.min_hole_mm))
    need("annular ring", (cls["via_diameter"] - cls["via_drill"]) / 2.0,
         profile.min_annular_ring_mm)
    if "diff_pair_width" in cls:
        need("diff_pair_width", cls["diff_pair_width"], profile.min_track_width_mm)
        need("diff_pair_gap", cls["diff_pair_gap"], profile.min_clearance_mm)
        need("diff_pair_via_gap", cls["diff_pair_via_gap"], profile.min_clearance_mm)
    if profile.min_microvia_diameter_mm is not None:
        need("microvia_diameter", cls["microvia_diameter"],
             profile.min_microvia_diameter_mm)
        need("microvia_drill", cls["microvia_drill"],
             profile.min_microvia_drill_mm)
    return bad


# --- the gate ---------------------------------------------------------------

@pytest.mark.parametrize("profile_key", sorted(FAB_PROFILES))
def test_every_emitted_class_meets_the_fab_floor(profile_key):
    profile = FAB_PROFILES[profile_key]
    ns = _settings(profile_key)
    names = {c["name"] for c in ns["classes"]}
    # The fixture must actually exercise every class kind, or the gate is vacuous.
    assert {"Default", "HighCurrent_Power", "Ground", "DiffPair_USB",
            "DiffPair", "Wide_3V3", "Signal"} <= names, names
    assert any(n.startswith("Current_") for n in names), names
    bad = [b for c in ns["classes"] for b in _below_floor(c, profile)]
    assert not bad, f"{profile_key}: sub-fab net class geometry: {bad}"


@pytest.mark.parametrize("profile_key", sorted(FAB_PROFILES))
def test_every_class_template_clamps_to_every_profile(profile_key):
    """Independent of which nets a spec happens to carry: each template, and a
    spread of current-driven tiers, is fab-legal after the clamp."""
    from kicad_mcp.authoring.board_spec import BoardSpec, resolve_design_rules
    from kicad_mcp.authoring.net_settings import _netclass_floors
    profile = FAB_PROFILES[profile_key]
    board = BoardSpec(layers=profile.supported_layers[0], fab_profile=profile_key)
    floors = _netclass_floors(board, resolve_design_rules(board))
    templates = [default_class_template(), HIGH_CURRENT_POWER_CLASS, POWER_CLASS,
                 GROUND_CLASS, DIFF_PAIR_USB_CLASS, DIFF_PAIR_CLASS,
                 *(_current_driven_class(t) for t in (0.05, 0.2, 0.6, 1.5, 3.0))]
    for tpl in templates:
        cls = tpl.to_kicad_dict()
        clamp_netclass_to_floors(cls, floors)
        assert not _below_floor(cls, profile), (profile_key, cls["name"])


# --- the clamp says what it did, and only acts when it must -----------------

def test_usb_pair_via_is_clamped_and_reported_on_jlcpcb_2layer():
    clamps: list = []
    ns = _settings("jlcpcb_2layer", clamps)
    usb = next(c for c in ns["classes"] if c["name"] == "DiffPair_USB")
    # drill -> the 0.30 hole floor; diameter -> drill + 2 x 0.13 annular.
    assert usb["via_drill"] == pytest.approx(0.30)
    assert usb["via_diameter"] == pytest.approx(0.56)
    got = {(c["netclass"], c["field"]): (c["requested"], c["clamped_to"])
           for c in clamps}
    assert got[("DiffPair_USB", "via_drill")] == (0.20, pytest.approx(0.30))
    assert got[("DiffPair_USB", "via_diameter")] == (0.45, pytest.approx(0.56))
    assert {c["netclass"] for c in clamps} == {"DiffPair_USB", "DiffPair"}
    assert all(c["clamped"] and c["source"] == "fab profile jlcpcb_2layer"
               for c in clamps)
    lines = netclass_clamp_warnings(clamps)
    assert len(lines) == 2 and all("clamped" in ln for ln in lines)
    assert any("'DiffPair_USB'" in ln and "via_drill 0.2 -> 0.3 mm" in ln
               for ln in lines)


@pytest.mark.parametrize("profile_key",
                         ["jlcpcb_hdi_6layer", "pcbway_hdi_multilayer"])
def test_a_profile_that_allows_the_small_via_keeps_it(profile_key):
    """An HDI process drills 0.15 mm: the clamp never touches a legal class.
    Since SR-2565 the pair via also follows the profile's Default (0.30/0.15 on
    both HDI profiles) instead of keeping the standard-process 0.45/0.20 — and
    lands ON the Default, so there is still nothing to clamp."""
    clamps: list = []
    ns = _settings(profile_key, clamps)
    usb = next(c for c in ns["classes"] if c["name"] == "DiffPair_USB")
    default = next(c for c in ns["classes"] if c["name"] == "Default")
    assert (usb["via_diameter"], usb["via_drill"]) == (
        default["via_diameter"], default["via_drill"]) == (0.30, 0.15)
    assert clamps == []


def test_clamp_never_lowers_and_holds_the_ring_not_just_the_diameters():
    cls = {"name": "X", "track_width": 1.0, "clearance": 0.5,
           "via_diameter": 0.5, "via_drill": 0.4}
    floors = NetClassFloors(track_width=0.127, clearance=0.127,
                            via_diameter=0.45, via_drill=0.30, annular_ring=0.13)
    recs = clamp_netclass_to_floors(cls, floors)
    # Both diameters clear their own floors; the 0.05 ring does not.
    assert [(r["field"], r["rule"]) for r in recs] == [
        ("via_diameter", "min annular ring")]
    assert cls == {"name": "X", "track_width": 1.0, "clearance": 0.5,
                   "via_diameter": 0.66, "via_drill": 0.4}


def test_impedance_width_is_reported_not_moved():
    cls = {"name": "Z50_ANT", "track_width": 0.10, "clearance": 0.15,
           "via_diameter": 0.6, "via_drill": 0.3}
    recs = clamp_netclass_to_floors(
        cls, NetClassFloors(track_width=0.127), keep_track_width=True)
    assert cls["track_width"] == 0.10
    assert [(r["field"], r["clamped"]) for r in recs] == [("track_width", False)]
    assert "NOT clamped" in netclass_clamp_warnings(recs)[0]


# --- the emitted project, end to end ---------------------------------------

def test_build_project_writes_a_fab_legal_pro_and_says_it_clamped(tmp_path):
    spec = {**SPEC, "board": {"layers": 2, "size_mm": [40, 30],
                              "fab_profile": "jlcpcb_2layer"}}
    result = build_project(spec, tmp_path, project_name="usb1895")
    pro = json.loads(Path(result["files"]["pro"]).read_text())
    rules = pro["board"]["design_settings"]["rules"]
    for cls in pro["net_settings"]["classes"]:
        assert cls["via_drill"] >= rules["min_through_hole_diameter"] - EPS, cls["name"]
        assert cls["via_diameter"] >= rules["min_via_diameter"] - EPS, cls["name"]
        assert ((cls["via_diameter"] - cls["via_drill"]) / 2.0
                >= rules["min_via_annular_width"] - EPS), cls["name"]
        assert cls["track_width"] >= rules["min_track_width"] - EPS, cls["name"]
        assert cls["clearance"] >= rules["min_clearance"] - EPS, cls["name"]
    assert {c["netclass"] for c in result["netclass_fab_clamps"]} == {
        "DiffPair_USB", "DiffPair"}
    assert any("'DiffPair_USB'" in w and "clamped" in w for w in result["warnings"])


def test_build_project_reports_nothing_when_nothing_was_clamped(tmp_path):
    spec = {**SPEC, "board": {"layers": 4, "size_mm": [40, 30],
                              "fab_profile": "jlcpcb_hdi_6layer"}}
    result = build_project(spec, tmp_path, project_name="hdi1895")
    assert "netclass_fab_clamps" not in result
    assert not any("fab floor" in w for w in result["warnings"])


# --- the other writer of net classes: apply_layout_rules_to_pro -------------

def test_apply_layout_rules_clamps_to_the_projects_own_rules(tmp_path):
    pro = tmp_path / "p.kicad_pro"
    pro.write_text(json.dumps({"board": {"design_settings": {"rules": {
        "min_clearance": 0.127, "min_track_width": 0.127,
        "min_via_diameter": 0.45, "min_via_annular_width": 0.13,
        "min_through_hole_diameter": 0.3}}}}))
    patch = LayoutRulesPatch(
        classes=[default_class_template(), DIFF_PAIR_USB_CLASS], assignments=[])
    out = apply_layout_rules_to_pro(pro, patch)
    usb = next(c for c in json.loads(pro.read_text())["net_settings"]["classes"]
               if c["name"] == "DiffPair_USB")
    assert (usb["via_diameter"], usb["via_drill"]) == (0.56, 0.3)
    assert {c["field"] for c in out["netclass_fab_clamps"]} == {
        "via_drill", "via_diameter"}
    assert len(out["warnings"]) == 1
    # The shared template is not mutated by the clamp.
    assert (DIFF_PAIR_USB_CLASS.via_diameter, DIFF_PAIR_USB_CLASS.via_drill) == (0.45, 0.20)


def test_apply_layout_rules_without_declared_rules_is_unchanged(tmp_path):
    pro = tmp_path / "p.kicad_pro"
    pro.write_text("{}")
    patch = LayoutRulesPatch(
        classes=[default_class_template(), DIFF_PAIR_USB_CLASS], assignments=[])
    out = apply_layout_rules_to_pro(pro, patch)
    assert out["netclass_fab_clamps"] == [] and out["warnings"] == []
    assert out["after"]["classes"] == [c.to_kicad_dict() for c in patch.classes]


def test_the_mcp_build_project_tool_carries_the_clamp_report(tmp_path):
    """The seam an agent actually calls, not just the library under it."""
    from kicad_mcp.tools import authoring
    tool = getattr(authoring.build_project, "fn", authoring.build_project)
    # No ``size_mm``: SPEC's parts sit at page coordinates (100, 50), which a
    # requested 40 x 30 outline at the origin does not contain — since SR-1899
    # that is reported as ``ok: False``, and it is not what this test is about.
    spec = {**SPEC, "board": {"layers": 2, "fab_profile": "jlcpcb_2layer"}}
    result = tool(spec, str(tmp_path), project_name="seam1895")
    assert result["ok"]
    assert {(c["netclass"], c["field"]) for c in result["netclass_fab_clamps"]} == {
        ("DiffPair_USB", "via_drill"), ("DiffPair_USB", "via_diameter"),
        ("DiffPair", "via_drill"), ("DiffPair", "via_diameter")}
    assert sum("was clamped" in w for w in result["warnings"]) == 2
