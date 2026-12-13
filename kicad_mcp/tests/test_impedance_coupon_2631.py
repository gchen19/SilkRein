"""Impedance test coupons (SR-2631): one TDR lane per controlled-impedance class.

The verification here does not trust the emitter's own numbers: the coupon FILE is
re-read with ``analyze_impedance`` (the library behind ``analyze_impedance_tool``),
its segments are measured from the s-expression, and KiCad's DRC grades it.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import math
import shutil
from itertools import pairwise
from pathlib import Path

import pytest

from kicad_mcp import sexpr
from kicad_mcp.analysis.impedance import (
    analyze_impedance,
    differential_z0_microstrip,
    microstrip_z0,
    parse_stackup,
)
from kicad_mcp.authoring.impedance_coupon import (
    declared_impedance_classes,
    emit_impedance_coupons,
)

needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")

# A 4-layer board: 0.21 mm prepreg / 1.065 mm core / 0.21 mm prepreg, εr 4.4.
_H, _ER, _T = 0.21, 4.4, 0.035
_STACKUP = f"""
    (stackup
      (layer "F.SilkS" (type "Top Silk Screen"))
      (layer "F.Mask" (type "Top Solder Mask") (thickness 0.01))
      (layer "F.Cu" (type "copper") (thickness {_T}))
      (layer "dielectric 1" (type "prepreg") (thickness {_H}) (material "FR4")
        (epsilon_r {_ER}) (loss_tangent 0.02))
      (layer "In1.Cu" (type "copper") (thickness {_T}))
      (layer "dielectric 2" (type "core") (thickness 1.065) (material "FR4")
        (epsilon_r {_ER}) (loss_tangent 0.02))
      (layer "In2.Cu" (type "copper") (thickness {_T}))
      (layer "dielectric 3" (type "prepreg") (thickness {_H}) (material "FR4")
        (epsilon_r {_ER}) (loss_tangent 0.02))
      (layer "B.Cu" (type "copper") (thickness {_T}))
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
    (5 "F.SilkS" user "F.Silkscreen") (25 "Edge.Cuts" user))
  (setup {stackup}
    (pad_to_mask_clearance 0))
  (net 0 "")
  (net 1 "GND")
  (net 2 "RF_FEED")
  (gr_rect (start 100 100) (end 140 130) (stroke (width 0.1) (type default)) (fill no)
    (layer "Edge.Cuts"))
  {extra}
)
"""

_DEFAULT = {"name": "Default", "clearance": 0.15, "track_width": 0.2, "via_diameter": 0.6,
            "via_drill": 0.3, "diff_pair_width": 0.2, "diff_pair_gap": 0.25,
            "diff_pair_via_gap": 0.25, "microvia_diameter": 0.3, "microvia_drill": 0.1,
            "wire_width": 6, "bus_width": 12, "line_style": 0, "priority": 2147483647,
            "pcb_color": "rgba(0, 0, 0, 0.000)", "schematic_color": "rgba(0, 0, 0, 0.000)"}


def _source(tmp_path: Path, *, stackup: bool = True, classes=(), patterns=(),
            extra: str = "", project: bool = True) -> Path:
    d = tmp_path / "src"
    d.mkdir()
    pcb = d / "board.kicad_pcb"
    pcb.write_text(_BOARD.format(stackup=_STACKUP if stackup else "", extra=extra))
    if project:
        (d / "board.kicad_pro").write_text(json.dumps({
            "meta": {"filename": "board.kicad_pro", "version": 3},
            "board": {"design_settings": {"rules": {"min_track_width": 0.127,
                                                    "min_clearance": 0.127}}},
            "net_settings": {"classes": [_DEFAULT, *classes],
                             "netclass_patterns": list(patterns)}}))
    return pcb


def _segments(pcb: Path) -> dict[str, list[tuple]]:
    """``{net name: [(start, end, width, layer)]}`` straight from the file."""
    doc = sexpr.load(pcb)
    names = {n[1]: n[2] for n in doc if sexpr.tag_of(n) == "net"}
    out: dict[str, list[tuple]] = {}
    for seg in doc:
        if sexpr.tag_of(seg) != "segment":
            continue
        net = sexpr.value_of(seg, "net")
        name = names.get(net, net)
        a, b = sexpr.first(seg, "start"), sexpr.first(seg, "end")
        out.setdefault(str(name), []).append(
            ((a[1], a[2]), (b[1], b[2]), sexpr.value_of(seg, "width"),
             sexpr.value_of(seg, "layer")))
    return out


_ACCEPT = [
    {"name": "RF50", "z0_ohm": 50, "layer": "F.Cu"},
    {"name": "USB90", "z0_ohm": 90, "kind": "differential", "layer": "F.Cu", "gap_mm": 0.15},
    # 0.3 mm gap: at 0.2 mm the offset-cavity pair (SR-3037) needs a 0.120 mm
    # trace, under the board's 0.127 mm rule (the centred model said 0.18 mm)
    {"name": "LVDS100", "z0_ohm": 100, "kind": "differential", "layer": "In1.Cu",
     "gap_mm": 0.3},
]


def _emit(tmp_path, pcb, **kw):
    kw.setdefault("run_drc", False)
    return emit_impedance_coupons(pcb, tmp_path / "out" / "coupon.kicad_pcb", **kw)


# --- geometry, read back from the written file --------------------------------------
def test_single_ended_lane_is_a_straight_line_of_the_class_width_and_length(tmp_path):
    pcb = _source(tmp_path)
    before = hashlib.sha256(pcb.read_bytes()).hexdigest()
    r = _emit(tmp_path, pcb, classes=[{"name": "RF50", "z0_ohm": 50, "layer": "F.Cu"}])
    assert r["ok"], r
    assert hashlib.sha256(pcb.read_bytes()).hexdigest() == before, "the board was written"
    (row,) = r["classes"]
    # the width is the stackup's 50 Ω width, by the closed form the analysis uses
    assert microstrip_z0(row["width_mm"], _H, _T, _ER) == pytest.approx(50.0, abs=0.05)
    assert row["model"] == "microstrip" and row["reference_layers"] == ["In1.Cu"]
    assert row["width_source"].startswith("solved")
    (seg,) = _segments(Path(r["coupon_pcb"]))["RF50"]
    (x0, y0), (x1, y1), width, layer = seg
    assert y0 == y1 and x1 - x0 == pytest.approx(150.0)
    assert width == pytest.approx(row["width_mm"], abs=1e-4) and layer == "F.Cu"
    assert r["length_mm"] == 150.0 and row["line_length_mm"] == 150.0


def test_length_is_a_parameter(tmp_path):
    r = _emit(tmp_path, _source(tmp_path), length_mm=75.0,
              classes=[{"z0_ohm": 50, "layer": "F.Cu"}])
    ((a, b, _w, _l),) = _segments(Path(r["coupon_pcb"]))["Z50_SE_F_Cu"]
    assert b[0] - a[0] == pytest.approx(75.0)
    assert r["board"]["size_mm"][0] < 100


def test_differential_lane_is_an_edge_coupled_pair_at_the_class_gap(tmp_path):
    r = _emit(tmp_path, _source(tmp_path), classes=[_ACCEPT[1]])
    (row,) = r["classes"]
    assert row["coupon_nets"] == ["USB90_P", "USB90_N"] and row["gap_mm"] == 0.15
    segs = _segments(Path(r["coupon_pcb"]))
    runs = {}
    for net in row["coupon_nets"]:
        longest = max(segs[net], key=lambda s: abs(s[1][0] - s[0][0]))
        (x0, y0), (x1, y1), width, layer = longest
        assert y0 == y1 and x1 - x0 == pytest.approx(150.0)      # the coupled run
        assert width == pytest.approx(row["width_mm"], abs=1e-4) and layer == "F.Cu"
        runs[net] = (x0, x1, y0)
    # same x extent, centre-to-centre = width + gap ⇒ edge-to-edge = the class gap
    assert runs["USB90_P"][:2] == runs["USB90_N"][:2]
    pitch = abs(runs["USB90_P"][2] - runs["USB90_N"][2])
    assert pitch - row["width_mm"] == pytest.approx(0.15, abs=1e-3)
    assert differential_z0_microstrip(row["width_mm"], _H, _T, 0.15, _ER) == \
        pytest.approx(90.0, abs=0.1)


def test_probe_and_ground_pads_sit_on_the_probe_pitch(tmp_path):
    r = _emit(tmp_path, _source(tmp_path), classes=_ACCEPT[:2])
    doc = sexpr.load(r["coupon_pcb"])
    pads: dict[str, list[tuple[float, float]]] = {}
    for fp in doc:
        if sexpr.tag_of(fp) != "footprint":
            continue
        at = sexpr.first(fp, "at")
        pad = sexpr.first(fp, "pad")
        assert [str(x) for x in pad[1:4]] == ["1", "thru_hole", "circle"]
        assert sexpr.first(pad, "size")[1:] == [1.5, 1.5] and sexpr.value_of(pad, "drill") == 0.9
        pads.setdefault(sexpr.first(pad, "net")[2], []).append((at[1], at[2]))
    (sx, sy), _ = sorted(pads["RF50"])
    # single-ended: a ground pad one pitch from each signal pad, same x
    assert (sx, pytest.approx(sy + 2.54)) in [(x, y) for x, y in pads["GND"]]
    # differential: G-S-S-G down one column at 2.54 mm
    px = min(x for x, _ in pads["USB90_P"])
    col = sorted(y for net in ("GND", "USB90_P", "USB90_N")
                 for x, y in pads[net] if x == px and y > sy + 3)
    assert len(col) == 4
    assert [round(b - a, 4) for a, b in pairwise(col)] == [2.54] * 3
    assert r["probe"] == {"pitch_mm": 2.54, "pad_mm": 1.5, "drill_mm": 0.9,
                          "layout": "single-ended: S with G beside it; differential: G-S-S-G"}


def test_wide_line_pushes_its_ground_pad_out_a_whole_pitch(tmp_path):
    r = _emit(tmp_path, _source(tmp_path),
              classes=[{"name": "FAT", "width_mm": 4.0, "layer": "F.Cu"}])
    (row,) = r["classes"]
    assert row["ground_pad_pitch_mm"] == pytest.approx(2 * 2.54)
    assert row["target_ohm"] is None and row["within_tolerance"] is None


def test_silk_label_names_class_target_and_layer(tmp_path):
    r = _emit(tmp_path, _source(tmp_path), classes=_ACCEPT)
    doc = sexpr.load(r["coupon_pcb"])
    texts = [t[1] for t in doc if sexpr.tag_of(t) == "gr_text"
             and sexpr.value_of(t, "layer") == "F.SilkS"]
    rows = {c["name"]: c for c in r["classes"]}
    lvds = f"LVDS100  100 ohm DIFF  In1.Cu  W={rows['LVDS100']['width_mm']:.3f}"
    for want in (f"RF50  50 ohm SE  F.Cu  W={rows['RF50']['width_mm']:.3f}  L=150mm",
                 f"USB90  90 ohm DIFF  F.Cu  W={rows['USB90']['width_mm']:.3f} S=0.150  L=150mm",
                 lvds + " S=0.300  L=150mm"):
        assert want in texts, texts
    assert any(t.startswith("IMPEDANCE COUPON  board  4L  1.6mm") for t in texts)


def test_coupon_shares_the_boards_stackup_and_planes_are_the_adjacent_layers(tmp_path):
    pcb = _source(tmp_path)
    r = _emit(tmp_path, pcb, classes=_ACCEPT)
    a, b = parse_stackup(pcb), parse_stackup(r["coupon_pcb"])
    assert [(x.name, x.kind, x.thickness_mm, x.eps_r) for x in a] == \
        [(x.name, x.kind, x.thickness_mm, x.eps_r) for x in b]
    rows = {c["name"]: c for c in r["classes"]}
    assert rows["LVDS100"]["model"] == "stripline"
    assert rows["LVDS100"]["reference_layers"] == ["F.Cu", "In2.Cu"]
    assert r["board"]["plane_layers"] == ["F.Cu", "In1.Cu", "In2.Cu"]
    doc = sexpr.load(r["coupon_pcb"])
    zones = [z for z in doc if sexpr.tag_of(z) == "zone"]
    planes = sorted(sexpr.value_of(z, "layer") for z in zones
                    if sexpr.first(z, "keepout") is None)
    assert planes == ["F.Cu", "In1.Cu", "In2.Cu"]
    assert all(sexpr.value_of(z, "net_name") == "GND" for z in zones
               if sexpr.first(z, "keepout") is None)
    # a lane's own signal layer carries a no-pour rule area: 2 F.Cu lanes + 1 In1 lane
    nopour = sorted(sexpr.value_of(z, "layer") for z in zones
                    if sexpr.first(z, "keepout") is not None)
    assert nopour == ["F.Cu", "F.Cu", "In1.Cu"]


# --- the analysis tool on the coupon's own traces -------------------------------------
def test_analysis_of_the_written_coupon_reproduces_each_target(tmp_path):
    """Acceptance: 50 Ω single-ended, 90 Ω and 100 Ω differential."""
    r = _emit(tmp_path, _source(tmp_path), classes=_ACCEPT)
    assert r["all_within_tolerance"] and r["tolerance_pct"] == 10.0
    coupon = r["coupon_pcb"]
    se = analyze_impedance(coupon, targets={"RF50": 50.0})
    net = next(n for n in se["nets"] if n["net"] == "RF50")
    assert net["kind"] == "microstrip" and net["layer"] == "F.Cu"
    assert net["within_tolerance"] and abs(net["deviation_pct"]) <= 0.5
    assert net["length_mm"] == pytest.approx(150.0)
    for name, gap, target, kind in (("USB90", 0.15, 90.0, "microstrip"),
                                    ("LVDS100", 0.3, 100.0, "stripline")):
        rep = analyze_impedance(coupon, diff_spacing_mm=gap)
        pair = next(p for p in rep["diff_pairs"] if p["pair"] == [f"{name}_P", f"{name}_N"])
        assert pair["z0_diff_ohm"] == pytest.approx(target, rel=0.005), name
        assert pair["length_skew_mm"] == 0.0
        leg = next(n for n in rep["nets"] if n["net"] == f"{name}_P")
        assert leg["kind"] == kind
    for row in r["classes"]:
        assert row["within_tolerance"] and abs(row["deviation_pct"]) <= 0.5
        assert row["analyzed_ohm"] == pytest.approx(row["target_ohm"], rel=0.005)


def test_a_declared_width_that_misses_its_target_is_drawn_and_named(tmp_path):
    r = _emit(tmp_path, _source(tmp_path),
              classes=[{"name": "THIN", "z0_ohm": 50, "width_mm": 0.15, "layer": "F.Cu"}])
    (row,) = r["classes"]
    want = microstrip_z0(0.15, _H, _T, _ER)
    assert want > 60                                  # a 0.15 mm line here is not 50 Ω
    assert row["width_mm"] == 0.15 and row["width_source"] == "class"
    assert row["analyzed_ohm"] == pytest.approx(want, abs=0.01)
    assert row["within_tolerance"] is False and not r["all_within_tolerance"]
    assert any("THIN" in w and "does not make its target" in w for w in r["warnings"])


# --- what the board declares ---------------------------------------------------------
def test_classes_come_from_the_project_when_none_are_passed(tmp_path):
    z50 = {**_DEFAULT, "name": "Z50_RF_FEED", "track_width": 0.38, "priority": 1}
    z52 = {**_DEFAULT, "name": "Z52_5_CLK_A", "track_width": 0.35, "priority": 1}
    usb = {**_DEFAULT, "name": "DiffPair_USB", "diff_pair_width": 0.2, "diff_pair_gap": 0.15,
           "priority": 8}
    idle = {**_DEFAULT, "name": "DiffPair", "diff_pair_gap": 0.25}      # no net assigned
    pcb = _source(
        tmp_path, classes=[z50, z52, usb, idle],
        patterns=[{"pattern": "RF_FEED", "netclass": "Z50_RF_FEED"},
                  {"pattern": "CLK.A", "netclass": "Z52_5_CLK_A"},
                  {"pattern": "USB_D+", "netclass": "DiffPair_USB"},
                  {"pattern": "USB_D-", "netclass": "DiffPair_USB"}],
        extra='(segment (start 105 110) (end 130 110) (width 0.38) (layer "B.Cu") (net 2))')
    got = {c.name: c for c in declared_impedance_classes(pcb)["classes"]}
    assert sorted(got) == ["DiffPair_USB", "Z50_RF_FEED", "Z52_5_CLK_A"]
    assert (got["Z50_RF_FEED"].kind, got["Z50_RF_FEED"].target_ohm,
            got["Z50_RF_FEED"].width_mm) == ("single", 50.0, 0.38)
    assert got["Z50_RF_FEED"].layer == "B.Cu"          # where the board routes it
    assert got["Z52_5_CLK_A"].target_ohm == 52.5 and got["Z52_5_CLK_A"].layer == "F.Cu"
    assert any("ASSUMED F.Cu" in n for n in got["Z52_5_CLK_A"].notes)
    usb_c = got["DiffPair_USB"]
    assert (usb_c.kind, usb_c.width_mm, usb_c.gap_mm, usb_c.target_ohm) == \
        ("differential", 0.2, 0.15, None)

    r = _emit(tmp_path, pcb)
    assert r["classes_from"].endswith("board.kicad_pro")
    rows = {c["name"]: c for c in r["classes"]}
    assert rows["Z50_RF_FEED"]["layer"] == "B.Cu"
    assert rows["Z50_RF_FEED"]["reference_layers"] == ["In2.Cu"]
    assert rows["Z50_RF_FEED"]["nets_on_board"] == ["RF_FEED"]
    d = rows["DiffPair_USB"]
    assert d["target_declared"] is False and d["within_tolerance"] is None
    assert d["analyzed_ohm"] == pytest.approx(
        differential_z0_microstrip(0.2, _H, _T, 0.15, _ER), abs=0.01)
    assert any("no target impedance" in w for w in r["warnings"])
    # undeclared targets do not decide the verdict
    assert r["all_within_tolerance"] == all(
        c["within_tolerance"] for c in r["classes"] if c["target_declared"])


def test_coupon_project_carries_the_boards_rules_and_a_class_per_lane(tmp_path):
    usb = {**_DEFAULT, "name": "DiffPair_USB", "clearance": 0.2, "diff_pair_width": 0.2,
           "diff_pair_gap": 0.15}
    pcb = _source(tmp_path, classes=[usb],
                  patterns=[{"pattern": "USB_D+", "netclass": "DiffPair_USB"}])
    r = _emit(tmp_path, pcb)
    pro = json.loads(Path(r["coupon_project"]).read_text())
    assert pro["board"]["design_settings"]["rules"]["min_track_width"] == 0.127
    assert pro["board"]["design_settings"]["rule_severities"] == {"lib_footprint_issues": "ignore"}
    classes = {c["name"]: c for c in pro["net_settings"]["classes"]}
    lane = classes["Coupon_DiffPair_USB"]
    assert (lane["track_width"], lane["diff_pair_gap"]) == (0.2, 0.15)
    assert lane["clearance"] == 0.15           # never wider than the pair's own gap
    assert pro["net_settings"]["netclass_patterns"] == [
        {"pattern": "DiffPair_USB_P", "netclass": "Coupon_DiffPair_USB"},
        {"pattern": "DiffPair_USB_N", "netclass": "Coupon_DiffPair_USB"}]
    assert pro["meta"]["filename"] == "coupon.kicad_pro"


# --- refusals ------------------------------------------------------------------------
def test_refusals_are_structured(tmp_path):
    pcb = _source(tmp_path)
    out = tmp_path / "o" / "c.kicad_pcb"
    assert emit_impedance_coupons(tmp_path / "no.kicad_pcb", out)["error"] == "pcb_not_found"
    assert emit_impedance_coupons(pcb, pcb)["error"] == "bad_out_pcb"
    assert emit_impedance_coupons(pcb, tmp_path / "c.txt")["error"] == "bad_out_pcb"
    none = emit_impedance_coupons(pcb, out, run_drc=False)
    assert none["error"] == "no_impedance_classes" and not out.exists()
    bad = emit_impedance_coupons(pcb, out, classes=[{"z0_ohm": 50, "layer": "In9.Cu"}])
    assert bad["error"] == "bad_class" and "In9.Cu" in bad["reason"]
    assert emit_impedance_coupons(pcb, out, classes=[{"layer": "F.Cu"}])["error"] == "bad_class"
    assert emit_impedance_coupons(pcb, out, classes=[{"z0_ohm": 50}],
                                  length_mm=0)["error"] == "bad_geometry"


def test_a_board_without_a_stackup_is_refused_not_given_a_substrate(tmp_path):
    pcb = _source(tmp_path, stackup=False)
    r = emit_impedance_coupons(pcb, tmp_path / "c.kicad_pcb", classes=[{"z0_ohm": 50}])
    assert r["ok"] is False and r["error"] == "no_stackup"
    assert not (tmp_path / "c.kicad_pcb").exists()


def test_a_pair_name_containing_the_polarity_token_still_pairs(tmp_path):
    r = _emit(tmp_path, _source(tmp_path),
              classes=[{"name": "MIPI_PAIR", "z0_ohm": 100, "kind": "differential",
                        "layer": "F.Cu", "gap_mm": 0.2}])
    (row,) = r["classes"]
    assert row["analyzed_ohm"] == pytest.approx(100.0, rel=0.005), row


# --- KiCad's own verdict --------------------------------------------------------------
@needs_cli
def test_coupon_is_drc_clean_and_its_planes_are_filled(tmp_path):
    """Acceptance: 0 violations, nothing unconnected, on the coupon KiCad saved."""
    r = _emit(tmp_path, _source(tmp_path), classes=_ACCEPT, run_drc=True)
    drc = r["drc"]
    assert drc["checked"], drc
    assert drc["violation_count"] == 0, drc["violations"]
    assert drc["unconnected_count"] == 0 and drc["verdict"] == "pass"
    assert drc["design_rules"]["builtin_rules"] is False
    assert r["planes_filled"] and "(filled_polygon" in Path(r["coupon_pcb"]).read_text()
    assert not [w for w in r["warnings"] if "NOT filled" in w]
    assert sorted(p.name for p in Path(r["coupon_pcb"]).parent.iterdir()) == [
        "coupon.drc.json", "coupon.kicad_pcb", "coupon.kicad_pro"]
    # KiCad re-saved the board on refill: the analysis still reads the same lines
    rep = analyze_impedance(r["coupon_pcb"], targets={"RF50": 50.0}, diff_spacing_mm=0.15)
    assert next(n for n in rep["nets"] if n["net"] == "RF50")["within_tolerance"]
    pair = next(p for p in rep["diff_pairs"] if p["pair"] == ["USB90_P", "USB90_N"])
    assert pair["z0_diff_ohm"] == pytest.approx(90.0, rel=0.005)
    assert math.isclose(r["board"]["size_mm"][0], 150 + 4.7 + 1.5 + 2 + 6, abs_tol=0.5)


@needs_cli
def test_registered_tool_through_the_server(tmp_path):
    from kicad_mcp import server

    pcb = _source(tmp_path)
    out = tmp_path / "mcp" / "coupon.kicad_pcb"
    res = asyncio.run(server.mcp._tool_manager.call_tool(
        "generate_impedance_coupons",
        {"pcb": str(pcb), "out_pcb": str(out), "length_mm": 60.0,
         "classes": [{"z0_ohm": 50, "layer": "F.Cu"}]}))
    assert res["ok"] and out.is_file() and res["length_mm"] == 60.0
    assert res["classes"][0]["within_tolerance"]
    assert res["drc"]["violation_count"] == 0 and res["drc"]["unconnected_count"] == 0
    assert res["panel"]["placed_on_panel_rail"] is False
