"""SR-2565 — the derived net classes follow the board's fab profile, and a class
that cannot leave a part's pads is named in the build result.

Before: only ``Default`` followed the fab profile. On ``jlcpcb_hdi_6layer``
(Default 0.10 / 0.10 / 0.30-0.15) the UFBGA-81 fixture's Ground class kept a
0.40 mm track and Power 0.30 mm, both wider than the 0.25 mm ball, with
0.60/0.30 vias and a 0.15 mm clearance a Default-legal fanout broke.
"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.netclass_fit import (
    netclass_pad_conflicts,
    pad_conflict_warnings,
    scale_classes_to_fab,
)

DATASETS = Path(__file__).parent / "datasets" / "bga_2549"
UFBGA81 = DATASETS / "ufbga81_stm32u073_hdi.spec.json"
BALL_MM = 0.25


def _classes(out: Path) -> dict:
    pro = json.loads((out / "b.kicad_pro").read_text())
    return {c["name"]: c for c in pro["net_settings"]["classes"]}


def _template(name, clearance, track, via, drill, **kw):
    return {"name": name, "clearance": clearance, "track_width": track,
            "via_diameter": via, "via_drill": drill, **kw}


def _dr(clearance, track, via, drill):
    return SimpleNamespace(default_clearance_mm=clearance, default_track_width_mm=track,
                           default_via_diameter_mm=via, default_via_drill_mm=drill)


def test_standard_default_leaves_every_template_untouched():
    classes = [_template("Power", 0.15, 0.30, 0.60, 0.30),
               _template("Ground", 0.15, 0.40, 0.60, 0.30)]
    before = json.dumps(classes)
    assert scale_classes_to_fab(classes, _dr(0.15, 0.20, 0.60, 0.30)) == []
    assert json.dumps(classes) == before


def test_coarser_default_never_widens_a_template():
    classes = [_template("Power", 0.15, 0.30, 0.60, 0.30)]
    assert scale_classes_to_fab(classes, _dr(0.20, 0.25, 0.80, 0.40)) == []
    assert classes[0]["track_width"] == 0.30


def test_hdi_default_scales_supply_but_not_impedance_or_current_geometry():
    classes = [
        _template("Ground", 0.15, 0.40, 0.60, 0.30),
        _template("HighCurrent_Power", 0.20, 0.50, 0.80, 0.40),
        _template("DiffPair_USB", 0.15, 0.20, 0.45, 0.20,
                  diff_pair_width=0.20, diff_pair_gap=0.15),
        _template("Wide_VIN", 0.10, 0.40, 0.30, 0.15),   # explicit: not a template
    ]
    recs = scale_classes_to_fab(classes, _dr(0.10, 0.10, 0.30, 0.15), source="hdi")
    g, hc, usb, wide = classes
    assert (g["clearance"], g["track_width"], g["via_diameter"], g["via_drill"]) \
        == (0.10, 0.20, 0.30, 0.15)
    assert hc["track_width"] == 0.50 and hc["via_diameter"] == 0.80
    assert hc["clearance"] < 0.20
    assert usb["diff_pair_width"] == 0.20 and usb["diff_pair_gap"] == 0.15
    assert usb["track_width"] == 0.20 and usb["clearance"] == 0.10
    # 0.45/0.20 x 0.5 would be 0.225/0.10: held at the Default, not under it
    assert (usb["via_diameter"], usb["via_drill"]) == (0.30, 0.15)
    assert wide["track_width"] == 0.40
    assert {r["netclass"] for r in recs} == {"Ground", "HighCurrent_Power", "DiffPair_USB"}
    assert all(r["source"] == "hdi" and r["scaled_to"] < r["template"] for r in recs)


def test_ufbga81_hdi_build_gives_supply_classes_that_leave_the_ball(tmp_path):
    spec = json.loads(UFBGA81.read_text())
    res = build_project(spec, str(tmp_path), project_name="b", schematic=False)
    assert res["ok"], res.get("reason")
    cls = _classes(tmp_path)
    default = cls["Default"]
    for name in ("Power", "Ground"):
        c = cls[name]
        assert c["track_width"] < BALL_MM, (name, c)
        assert c["clearance"] == default["clearance"], (name, c)
        assert c["via_diameter"] == default["via_diameter"], (name, c)
        assert c["via_drill"] == default["via_drill"], (name, c)
    assert cls["DiffPair_USB"]["clearance"] == default["clearance"]
    assert cls["DiffPair_USB"]["via_diameter"] <= default["via_diameter"]
    scaled = {r["netclass"] for r in res["netclass_fab_scaling"]}
    assert {"Power", "Ground", "DiffPair_USB"} <= scaled
    assert any("netclass_fab_scaling" in w for w in res["warnings"])
    # no class left that cannot leave the BGA's balls
    assert not [c for c in res.get("netclass_pad_conflicts", []) if c["ref"] == "U1"]


def test_standard_profile_build_keeps_the_templates(tmp_path):
    spec = json.loads(UFBGA81.read_text())
    spec["board"] = {"layers": 6, "fab_profile": "jlcpcb_6layer"}
    res = build_project(spec, str(tmp_path), project_name="b", schematic=False)
    cls = _classes(tmp_path)
    assert "netclass_fab_scaling" not in res
    assert (cls["Ground"]["track_width"], cls["Power"]["track_width"]) == (0.40, 0.30)
    # ... and the same templates on 0.25 mm balls are now named, per part
    u1 = [c for c in res["netclass_pad_conflicts"] if c["ref"] == "U1"]
    by_class = {c["netclass"]: c for c in u1}
    assert by_class["Ground"]["track_wider_than_pad"]
    assert by_class["Power"]["track_wider_than_pad"]
    assert by_class["Ground"]["pad_min_mm"] == BALL_MM
    assert any("cannot leave U1's pads" in w for w in res["warnings"])


def test_pad_conflicts_ignore_same_net_neighbours(monkeypatch):
    from kicad_mcp.authoring import pcb_writer
    # three 0.3 mm pads, 0.2 mm apart: 1 and 2 share GND, 3 is SIG
    monkeypatch.setitem(pcb_writer.FOOTPRINT_CATALOG, "test:fp2565", {
        "pads": [("1", (0.0, 0.0), (0.3, 0.3)), ("2", (0.5, 0.0), (0.3, 0.3)),
                 ("3", (1.0, 0.0), (0.3, 0.3))]})
    circuit = SimpleNamespace(
        parts=[SimpleNamespace(ref="U9", footprint="test:fp2565")],
        nets=[SimpleNamespace(name="GND", nodes=[("U9", "1"), ("U9", "2")]),
              SimpleNamespace(name="SIG", nodes=[("U9", "3")])])
    ns = {"classes": [_template("Ground", 0.15, 0.20, 0.6, 0.3)],
          "netclass_patterns": [{"pattern": "GND", "netclass": "Ground"}]}
    got = netclass_pad_conflicts(circuit, ns)
    # pad 1's only other-net neighbour is pad 3 (0.7 mm away); pad 2 sits 0.2 from it
    assert [(c["ref"], c["pads"]) for c in got] == [("U9", ["2"])]
    assert got[0]["clearance_over_half_gap"] and not got[0]["track_wider_than_pad"]
    assert got[0]["pad_gap_mm"] == pytest.approx(0.2)
    assert "U9" in pad_conflict_warnings(got)[0]
