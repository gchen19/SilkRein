"""Impedance coupons on a panel rail (SR-2640): ``panelize(panel={…, "coupons": …})``.

Everything is read back from the WRITTEN panel: the coupon's footprints, tracks and
zones are located in the file, the lanes are re-analysed with ``analyze_impedance``
and KiCad's DRC grades the panel under the project the panel is given.
"""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import pytest

from kicad_mcp import sexpr
from kicad_mcp.analysis.impedance import analyze_impedance
from kicad_mcp.authoring.panel_coupons import parse_coupon_spec
from kicad_mcp.authoring.panelize import panelize, parse_panel_spec

needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")

_STACKUP = """
    (stackup
      (layer "F.SilkS" (type "Top Silk Screen"))
      (layer "F.Mask" (type "Top Solder Mask") (thickness 0.01))
      (layer "F.Cu" (type "copper") (thickness 0.035))
      (layer "dielectric 1" (type "prepreg") (thickness 0.21) (material "FR4")
        (epsilon_r 4.4) (loss_tangent 0.02))
      (layer "In1.Cu" (type "copper") (thickness 0.035))
      (layer "dielectric 2" (type "core") (thickness 1.065) (material "FR4")
        (epsilon_r 4.4) (loss_tangent 0.02))
      (layer "In2.Cu" (type "copper") (thickness 0.035))
      (layer "dielectric 3" (type "prepreg") (thickness 0.21) (material "FR4")
        (epsilon_r 4.4) (loss_tangent 0.02))
      (layer "B.Cu" (type "copper") (thickness 0.035))
      (layer "B.Mask" (type "Bottom Solder Mask") (thickness 0.01))
      (layer "B.SilkS" (type "Bottom Silk Screen"))
      (copper_finish "None")
      (dielectric_constraints no)
    )"""

_BOARD = """(kicad_pcb (version 20241229) (generator "test") (generator_version "9.0")
  (general (thickness 1.6))
  (paper "A4")
  (layers
    (0 "F.Cu" signal) (4 "In1.Cu" power) (6 "In2.Cu" power) (2 "B.Cu" signal)
    (5 "F.SilkS" user "F.Silkscreen") (37 "F.Fab" user) (25 "Edge.Cuts" user))
  (setup {stackup}
    (pad_to_mask_clearance 0))
  {nets}
  (gr_rect (start 0 0) (end {w} 25) (stroke (width 0.1) (type default)) (fill no)
    (layer "Edge.Cuts"))
)
"""
_NETS = '(net 0 "")\n  (net 1 "GND")\n  (net 2 "RF_FEED")'
_DEFAULT = {"name": "Default", "clearance": 0.15, "track_width": 0.2, "via_diameter": 0.6,
            "via_drill": 0.3, "diff_pair_width": 0.2, "diff_pair_gap": 0.25,
            "diff_pair_via_gap": 0.25, "microvia_diameter": 0.3, "microvia_drill": 0.1,
            "wire_width": 6, "bus_width": 12, "line_style": 0, "priority": 2147483647,
            "pcb_color": "rgba(0, 0, 0, 0.000)", "schematic_color": "rgba(0, 0, 0, 0.000)"}
_CLASSES = [
    {"name": "RF50", "z0_ohm": 50, "layer": "F.Cu"},
    {"name": "USB90", "z0_ohm": 90, "kind": "differential", "layer": "F.Cu", "gap_mm": 0.15},
]
#: frame 3 + SE lane 7.84 + diff lane 12.92 + frame 3, plus 1 mm clear above and below
_RAIL_NEEDED = 28.8


def _source(tmp_path: Path, width: float = 65.0, *, nets: str = _NETS) -> Path:
    d = tmp_path / "src"
    d.mkdir(exist_ok=True)
    pcb = d / "board.kicad_pcb"
    pcb.write_text(_BOARD.format(stackup=_STACKUP, nets=nets, w=width))
    (d / "board.kicad_pro").write_text(json.dumps({
        "meta": {"filename": "board.kicad_pro", "version": 3},
        "board": {"design_settings": {"rules": {"min_track_width": 0.127,
                                                "min_clearance": 0.127}}},
        "net_settings": {"meta": {"version": 4}, "classes": [_DEFAULT],
                         "netclass_patterns": []}}))
    return pcb


def _panel(tmp_path: Path, cols: int = 3, width: float = 65.0, **coupons):
    pcb = _source(tmp_path, width)
    out = tmp_path / "panel" / "panel.kicad_pcb"
    spec = {"rows": 1, "cols": cols, "coupons": {"classes": _CLASSES, **coupons}}
    return pcb, out, panelize(pcb, out, spec)


def _coupon_items(pcb: Path) -> list[tuple[str, list]]:
    """``[(tag, node)]`` for every top-level item on a CPN_ net."""
    doc = sexpr.load(pcb)
    names = {n[1]: n[2] for n in doc if sexpr.tag_of(n) == "net"}
    out = []
    for node in doc[1:]:
        refs = [r for r in sexpr.find_all(node, "net") if len(r) >= 2]
        nets = {str(names.get(r[1], r[1]) if isinstance(r[1], int) else r[1]) for r in refs}
        if any(n.startswith("CPN_") for n in nets):
            out.append((sexpr.tag_of(node), node))
    return out


def _xy(node: list) -> list[tuple[float, float]]:
    """Absolute points of an item (a footprint's own ``at``; its pads are local)."""
    if sexpr.tag_of(node) == "footprint":
        at = sexpr.first(node, "at")
        return [(float(at[1]), float(at[2]))]
    return [(float(n[1]), float(n[2])) for tag in ("at", "start", "end", "xy")
            for n in sexpr.find_all(node, tag) if len(n) >= 3]


# --- the spec -------------------------------------------------------------------------
@pytest.mark.parametrize(("raw", "sides", "match"), [
    ({"rail": "middle"}, "top_bottom", "not in"),
    ({"rail": "left"}, "top_bottom", "has none"),      # SR-2711: side rails need one
    ({"rail": "bottom"}, "left_right", "has none"),
    ({}, "none", "has none"),
    ({"fit": "squeeze"}, "top_bottom", "fit"),
    ({"bogus": 1}, "top_bottom", "unknown key"),
    ({"length_mm": 40, "min_length_mm": 60}, "top_bottom", "exceeds"),
    ({"pad_mm": 0.8, "drill_mm": 0.9}, "top_bottom", "pad_mm > drill_mm"),
])
def test_bad_coupon_specs_are_refused_at_parse(raw, sides, match):
    with pytest.raises(ValueError, match=match):
        parse_coupon_spec(raw, sides)


def test_coupons_absent_or_false_means_no_coupon():
    assert parse_coupon_spec(None, "top_bottom") is None
    assert parse_coupon_spec(False, "top_bottom") is None
    assert parse_panel_spec({"rows": 1, "cols": 1}).coupons is None
    assert parse_coupon_spec(True, "all").rail == "bottom"


def test_panel_without_coupons_is_unchanged(tmp_path):
    pcb = _source(tmp_path)
    r = panelize(pcb, tmp_path / "p.kicad_pcb", {"rows": 1, "cols": 2})
    assert "coupons" not in r and r["panel"]["coupons"] is None
    # SR-2712: the panel gets the source's rules re-keyed per copy — but no lane class.
    pro = json.loads((tmp_path / "p.kicad_pro").read_text())
    assert not any(c["name"].startswith("Coupon_")
                   for c in pro["net_settings"]["classes"])
    assert "CPN_" not in (tmp_path / "p.kicad_pcb").read_text()


# --- rail width -----------------------------------------------------------------------
def test_coupon_rail_is_derived_from_the_lanes_and_only_that_rail_widens(tmp_path):
    _pcb, _out, r = _panel(tmp_path)
    c = r["coupons"]
    assert c["placed_on_panel_rail"] and c["rail"] == "bottom"
    assert c["required_rail_mm"] == _RAIL_NEEDED and c["rail_mm"] == _RAIL_NEEDED
    assert c["rail_mm_source"] == "derived from the coupon lanes"
    assert r["rails_mm"]["bottom"] == _RAIL_NEEDED
    assert r["rails_mm"]["top"] == r["panel"]["rail_mm"] < _RAIL_NEEDED


def test_declared_coupon_rail_too_narrow_is_refused_naming_the_width(tmp_path):
    with pytest.raises(ValueError, match=rf"need a {_RAIL_NEEDED:g} mm rail"):
        _panel(tmp_path, rail_mm=20)
    assert not (tmp_path / "panel" / "panel.kicad_pcb").exists()


def test_declared_coupon_rail_wide_enough_is_used_as_stated(tmp_path):
    _pcb, _out, r = _panel(tmp_path, rail_mm=32, rail="top")
    assert r["rails_mm"]["top"] == 32 and r["coupons"]["rail_mm"] == 32
    y0, y1 = r["coupons"]["rail_band_y_mm"]
    assert (y0, y1) == (0.0, 32)


# --- confinement ----------------------------------------------------------------------
def test_coupon_copper_is_confined_to_the_rail_clear_of_features(tmp_path):
    _pcb, out, r = _panel(tmp_path)
    c = r["coupons"]
    y0, y1 = c["rail_band_y_mm"]
    x0, oy0, x1, oy1 = c["outline_mm"]
    assert y0 + 1.0 - 1e-6 <= oy0 and oy1 <= y1 - 1.0 + 1e-6        # 1 mm off the cut edges
    items = _coupon_items(out)
    tags = {t for t, _ in items}
    assert {"footprint", "segment", "zone"} <= tags
    for _tag, node in items:
        for x, y in _xy(node):
            assert x0 - 1e-6 <= x <= x1 + 1e-6 and oy0 - 1e-6 <= y <= oy1 + 1e-6, (x, y)
    # every tooling hole and fiducial in the band is >= 1 mm + its radius off the outline
    feats = [(t["at_mm"], t["diameter_mm"] / 2) for t in r["tooling_holes"]]
    feats += [(f["at_mm"], f["mask_mm"] / 2) for f in r["fiducials"]]
    in_band = [(p, rad) for p, rad in feats if y0 <= p[1] <= y1]
    assert in_band, "the bottom rail carries tooling holes / fiducials"
    for (fx, _fy), rad in in_band:
        assert fx + rad + 1.0 <= x0 + 1e-6 or fx - rad - 1.0 >= x1 - 1e-6
    # tabs (and the mouse bites inside them) never reach the coupon
    for tab in r["tabs"]:
        assert tab["centre_mm"][1] < oy0 - 1.0


def test_coupon_nets_are_their_own_and_board_nets_untouched(tmp_path):
    _pcb, out, r = _panel(tmp_path)
    text = out.read_text()
    assert r["coupons"]["nets"] == ["CPN_GND", "CPN_RF50", "CPN_USB90_N", "CPN_USB90_P"]
    for k in (1, 2, 3):
        assert f'"GND_{k}"' in text and f'"RF_FEED_{k}"' in text
    assert '"GND"' not in text
    ids = [int(m) for m in re.findall(r'^\t\(net (\d+) "', text, re.MULTILINE)]
    assert ids == list(range(len(ids))), "net table must stay dense and unique"


def test_table_less_source_gets_name_only_coupon_nets(tmp_path):
    pcb = _source(tmp_path, nets="")
    out = tmp_path / "p.kicad_pcb"
    r = panelize(pcb, out, {"rows": 1, "cols": 3, "coupons": {"classes": _CLASSES[:1]}})
    text = out.read_text()
    assert not re.search(r"^\t\(net \d+", text, re.MULTILINE)
    assert '(net "CPN_GND")' in text and '(net "CPN_RF50")' in text
    assert "net_name" not in text
    assert r["coupons"]["classes"][0]["within_tolerance"] is True


# --- length rule ----------------------------------------------------------------------
def test_full_length_line_when_the_rail_holds_it(tmp_path):
    _pcb, _out, r = _panel(tmp_path)
    c = r["coupons"]
    assert c["length_mm"] == 150.0 and c["length_rule"] == "requested length fits the rail"


def test_narrow_panel_shortens_the_line_and_says_so(tmp_path):
    _pcb, _out, r = _panel(tmp_path, cols=2)
    c = r["coupons"]
    assert 50 <= c["length_mm"] < 150 and c["length_mm"] == int(c["length_mm"])
    assert c["length_rule"].startswith("shortened from 150 mm")
    assert any("not the requested 150 mm" in w for w in r["warnings"])
    run = c["clear_run_mm"][1] - c["clear_run_mm"][0]
    assert c["outline_mm"][2] - c["outline_mm"][0] <= run + 1e-6
    for row in c["classes"]:
        assert row["within_tolerance"] is True


def test_fit_refuse_names_the_missing_width(tmp_path):
    with pytest.raises(ValueError, match=r"needs \d+ mm more panel width \(fit='refuse'\)"):
        _panel(tmp_path, cols=2, fit="refuse")


def test_too_narrow_even_for_the_minimum_is_refused(tmp_path):
    with pytest.raises(ValueError, match="min_length_mm does not fit"):
        _panel(tmp_path, cols=1, width=40.0)


def test_vscore_lines_cut_the_rail_and_the_coupon_avoids_them(tmp_path):
    pcb = _source(tmp_path)
    out = tmp_path / "v.kicad_pcb"
    r = panelize(pcb, out, {"rows": 1, "cols": 3, "break_method": "v_score",
                            "coupons": {"classes": _CLASSES, "min_length_mm": 30}})
    c = r["coupons"]
    x0, _y0, x1, _y1 = c["outline_mm"]
    assert r["vscore_lines_mm"]["x"], "a 3-column V-score panel scores through its rails"
    for x in r["vscore_lines_mm"]["x"]:
        assert x <= x0 - 1.0 + 1e-6 or x >= x1 + 1.0 - 1e-6
    assert 30 <= c["length_mm"] < 65


# --- the panel is graded and re-analysed -----------------------------------------------
def test_lanes_are_reanalysed_on_the_panel_file(tmp_path):
    _pcb, out, r = _panel(tmp_path)
    c = r["coupons"]
    assert c["all_within_tolerance"] is True
    rf, usb = c["classes"]
    assert rf["panel_nets"] == ["CPN_RF50"] and rf["analyzed_length_mm"] == 150.0
    assert usb["panel_nets"] == ["CPN_USB90_P", "CPN_USB90_N"]
    # independently: analyze the written panel ourselves
    rep = analyze_impedance(out, targets={"CPN_RF50": 50.0})
    (net,) = [n for n in rep["nets"] if n["net"] == "CPN_RF50"]
    assert net["z0_ohm"] == pytest.approx(50.0, rel=0.02) and net["layer"] == "F.Cu"


def test_panel_project_carries_the_coupon_classes(tmp_path):
    _pcb, out, r = _panel(tmp_path)
    pro = json.loads(out.with_suffix(".kicad_pro").read_text())
    pats = {p["pattern"]: p["netclass"] for p in pro["net_settings"]["netclass_patterns"]}
    assert pats["CPN_USB90_P"] == "Coupon_USB90"
    cls = next(c for c in pro["net_settings"]["classes"] if c["name"] == "Coupon_USB90")
    assert cls["diff_pair_gap"] == 0.15 and cls["clearance"] <= 0.15
    assert r["coupons"]["panel_project"] == str(out.with_suffix(".kicad_pro"))



def test_panel_project_keeps_the_board_copies_classes(tmp_path):
    """SR-2712: the coupon project used to REPLACE the source's patterns with the lanes'."""
    pcb = _source(tmp_path)
    pro_path = pcb.with_suffix(".kicad_pro")
    doc = json.loads(pro_path.read_text())
    doc["net_settings"]["classes"].append(dict(_DEFAULT, name="RF", clearance=0.3,
                                               priority=0))
    doc["net_settings"]["netclass_patterns"] = [{"pattern": "RF_FEED", "netclass": "RF"}]
    pro_path.write_text(json.dumps(doc))
    out = tmp_path / "panel" / "panel.kicad_pcb"
    panelize(pcb, out, {"rows": 1, "cols": 3, "coupons": {"classes": _CLASSES}})
    pro = json.loads(out.with_suffix(".kicad_pro").read_text())
    pats = {p["pattern"]: p["netclass"] for p in pro["net_settings"]["netclass_patterns"]}
    assert all(pats.get(f"RF_FEED_{k}") == "RF" for k in (1, 2, 3)), pats
    assert pats["CPN_RF50"] == "Coupon_RF50" and "RF_FEED" not in pats

@needs_cli
def test_panel_with_coupon_is_drc_clean(tmp_path):
    from kicad_mcp.drc import run_drc

    _pcb, out, _r = _panel(tmp_path)
    res = run_drc(out, schematic_parity=False, refill_zones=True)
    assert res.report is not None
    errors = [v for v in res.report["violations"] if v["severity"] == "error"]
    assert errors == [], [(v["type"], v["description"]) for v in errors]
    assert res.report.get("unconnected_items", []) == []
    # what warnings remain are the 3 mm top rail's fiducial labels, not the coupon
    for v in res.report["violations"]:
        assert v["type"] == "silk_edge_clearance", v
        assert all("CPN_" not in (i.get("description") or "") for i in v.get("items", []))
