"""Component-height derivation (issue SR-90, session 1).

Covers the three-source preference order (STEP → generated WRL → package
heuristic → unknown), STEP-header unit handling, and the KiCad model-block
transform — anchored on the in-repo Ultra Librarian STEP files whose package
heights are datasheet-known:

* ``ul_TPS61235PRWLR/RWL0009A.stp`` — TPS61235P, 2.5×2.5 mm WQFN, package
  height **1.0 mm max** (TI SLVSDV8). UL authors Y-up + ships
  ``(rotate (xyz -90 0 0))``; measured board-frame top = 0.975 mm.
* ``ul_BQ25622RYKR/RYK0018A.stp`` — BQ25622 WQFN, package height
  **0.8 mm max** (TI SLUSE41). Measured board-frame top = 0.775 mm.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.threed.bodies import rectangular_body, write_wrl
from kicad_mcp.threed.heights import (
    Bbox3,
    ModelRef,
    heuristic_height_mm,
    height_report,
    iter_pcb_footprints,
    model_z_span_mm,
    part_heights,
    step_bbox_mm,
    step_unit_scale_mm,
)

REPO = Path(__file__).resolve().parents[2]
UL_TPS61235 = REPO / "solar_charger" / "ul_TPS61235PRWLR" / "RWL0009A.stp"
UL_BQ25622 = REPO / "solar_charger" / "ul_BQ25622RYKR" / "RYK0018A.stp"


# ---------------------------------------------------------------------------
# STEP units
# ---------------------------------------------------------------------------

_STEP_HEADER_MM = (
    "#1=(LENGTH_UNIT()NAMED_UNIT(*)SI_UNIT(.MILLI.,.METRE.));\n"
)
_STEP_HEADER_M = (
    "#1=(LENGTH_UNIT()NAMED_UNIT(*)SI_UNIT($,.METRE.));\n"
)
_STEP_HEADER_INCH = (
    "#1=(CONVERSION_BASED_UNIT('INCH',#2)LENGTH_UNIT()NAMED_UNIT(#3));\n"
)


def _synth_step(header: str, points: list[tuple[float, float, float]]) -> str:
    body = "".join(
        f"#{10 + i}=CARTESIAN_POINT('',({x},{y},{z}));\n"
        for i, (x, y, z) in enumerate(points)
    )
    return "ISO-10303-21;\nHEADER;\nENDSEC;\nDATA;\n" + header + body + "ENDSEC;\n"


def test_step_unit_scale_variants():
    assert step_unit_scale_mm(_STEP_HEADER_MM) == (1.0, "mm")
    assert step_unit_scale_mm(_STEP_HEADER_M) == (1000.0, "m")
    assert step_unit_scale_mm(_STEP_HEADER_INCH) == (25.4, "inch")
    scale, name = step_unit_scale_mm("no units here")
    assert scale == 1.0 and name == "assumed_mm"


def test_step_bbox_applies_units(tmp_path: Path):
    pts = [(0.0, 0.0, 0.0), (2.0, 3.0, 1.5)]
    mm = tmp_path / "mm.step"
    mm.write_text(_synth_step(_STEP_HEADER_MM, pts))
    inch = tmp_path / "inch.step"
    inch.write_text(_synth_step(_STEP_HEADER_INCH, pts))

    bmm, unit = step_bbox_mm(mm)
    assert unit == "mm"
    assert bmm.extents == pytest.approx((2.0, 3.0, 1.5))

    binch, unit = step_bbox_mm(inch)
    assert unit == "inch"
    assert binch.extents == pytest.approx((50.8, 76.2, 38.1))


def test_step_bbox_no_points(tmp_path: Path):
    empty = tmp_path / "empty.step"
    empty.write_text("ISO-10303-21;\nDATA;\nENDSEC;\n")
    bbox, reason = step_bbox_mm(empty)
    assert bbox is None
    assert "no CARTESIAN_POINT" in reason


# ---------------------------------------------------------------------------
# Model-block transform (KiCad convention: negated angles, X innermost)
# ---------------------------------------------------------------------------


def test_rotation_convention_ul_yup():
    """A Y-up body y∈[0,1] with the UL rotate (-90,0,0) must land at
    board-z ∈ [0,1] (above the board), NOT below it."""
    bbox = Bbox3(-1, 1, 0.0, 1.0, -1, 1)
    zmin, zmax = model_z_span_mm(bbox, ModelRef("x", rotate_deg=(-90, 0, 0)))
    assert (zmin, zmax) == pytest.approx((0.0, 1.0))
    # The opposite sign flips the body under the board.
    zmin, zmax = model_z_span_mm(bbox, ModelRef("x", rotate_deg=(90, 0, 0)))
    assert (zmin, zmax) == pytest.approx((-1.0, 0.0))


def test_scale_and_offset_applied():
    bbox = Bbox3(0, 1, 0, 1, 0.0, 2.0)
    zmin, zmax = model_z_span_mm(
        bbox, ModelRef("x", offset_mm=(0, 0, 1.0), scale=(1, 1, 0.5)))
    assert (zmin, zmax) == pytest.approx((1.0, 2.0))


@pytest.mark.skipif(not UL_TPS61235.is_file(), reason="UL STEP fixture absent")
def test_real_step_tps61235_wqfn_height():
    bbox, unit = step_bbox_mm(UL_TPS61235)
    assert unit == "mm"
    # Body XZ (model frame) = the 2.5 x 2.5 mm WQFN footprint; Y = height.
    assert bbox.extents == pytest.approx((2.5, 1.0, 2.5), abs=0.01)
    zmin, zmax = model_z_span_mm(bbox, ModelRef("x", rotate_deg=(-90, 0, 0)))
    # Package height max 1.0 mm (TI SLVSDV8): body top 0.975 mm above the
    # seating plane, pad metal 25 µm proud below it.
    assert zmax == pytest.approx(0.975, abs=0.01)
    assert zmin == pytest.approx(-0.025, abs=0.01)


@pytest.mark.skipif(not UL_BQ25622.is_file(), reason="UL STEP fixture absent")
def test_real_step_bq25622_wqfn_height():
    bbox, unit = step_bbox_mm(UL_BQ25622)
    assert unit == "mm"
    zmin, zmax = model_z_span_mm(bbox, ModelRef("x", rotate_deg=(-90, 0, 0)))
    # Package height max 0.8 mm (TI SLUSE41).
    assert zmax == pytest.approx(0.775, abs=0.01)
    assert zmax <= 0.8


# ---------------------------------------------------------------------------
# Heuristic table
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("footprint,expected", [
    ("Resistor_SMD:R_0603_1608Metric", 0.55),
    ("kicad_mcp:R_0603", 0.55),
    ("Capacitor_SMD:C_1206_3216Metric", 1.8),
    ("Package_SO:SOIC-8_3.9x4.9mm_P1.27mm", 1.75),
    ("Package_SO:TSSOP-20_4.4x6.5mm_P0.65mm", 1.2),
    ("Package_TO_SOT_SMD:SOT-23-5", 1.45),
    ("Package_DFN_QFN:QFN-20-1EP_4x4mm_P0.5mm_EP2.5x2.5mm", 1.0),
    ("Capacitor_SMD:C_Elec_6.3x7.7", 7.7),          # height from name (DxH)
    ("Capacitor_THT:C_Radial_D10.0mm_H12.5mm_P5.00mm", 12.5),  # _H…mm
    ("Connector_USB:USB_C_Receptacle_GCT_USB4085", 3.3),
    ("Diode_SMD:D_SOD-123", 1.35),
    ("kicad_mcp:MountingHole", 0.0),
])
def test_heuristic_heights(footprint: str, expected: float):
    h, note = heuristic_height_mm(footprint)
    assert h == pytest.approx(expected), note


def test_heuristic_unknown_family():
    h, note = heuristic_height_mm("Foo:MYSTERY-99")
    assert h is None
    assert "no family heuristic" in note


# ---------------------------------------------------------------------------
# Whole-board derivation off a .kicad_pcb
# ---------------------------------------------------------------------------

# Minimal synthetic board: one footprint carrying a (model …) block plus one
# mystery footprint with no model and no family match.
_SYNTH_PCB = """(kicad_pcb
	(version 20241229)
	(generator "test")
	(general
		(thickness 1.6)
	)
	(layers
		(0 "F.Cu" signal)
		(2 "B.Cu" signal)
		(25 "Edge.Cuts" user)
	)
	(footprint "Test:WithModel"
		(layer "F.Cu")
		(at 100 50)
		(property "Reference" "U1"
			(at 0 0 0)
			(layer "F.SilkS")
		)
		(pad "1" smd rect
			(at -1 0)
			(size 1 1)
			(layers "F.Cu")
		)
		(pad "2" smd rect
			(at 1 0)
			(size 1 1)
			(layers "F.Cu")
		)
		(model "{model_path}"
			(offset
				(xyz 0 0 {offset_z})
			)
			(scale
				(xyz 1 1 1)
			)
			(rotate
				(xyz {rot_x} 0 0)
			)
		)
	)
	(footprint "Foo:MYSTERY"
		(layer "B.Cu")
		(at 110 55 90)
		(property "Reference" "X1"
			(at 0 0 0)
			(layer "B.SilkS")
		)
		(pad "1" smd rect
			(at 0 0 90)
			(size 2 1)
			(layers "B.Cu")
		)
	)
	(gr_rect
		(start 95 45)
		(end 125 65)
		(layer "Edge.Cuts")
	)
)
"""


def _write_synth_pcb(tmp_path: Path, model_path: str, *, rot_x: float = 0.0,
                     offset_z: float = 0.0) -> Path:
    pcb = tmp_path / "board.kicad_pcb"
    pcb.write_text(_SYNTH_PCB.format(
        model_path=model_path, rot_x=rot_x, offset_z=offset_z))
    return pcb


def test_step_source_preferred_over_heuristic(tmp_path: Path):
    step = tmp_path / "body.step"
    step.write_text(_synth_step(
        _STEP_HEADER_MM, [(-2.0, -2.0, 0.0), (2.0, 2.0, 3.0)]))
    pcb = _write_synth_pcb(tmp_path, "${KIPRJMOD}/body.step")

    parts = {p.ref: p for p in part_heights(pcb)}
    u1 = parts["U1"]
    assert u1.height_source == "step"
    assert not u1.height_unknown
    assert u1.height_mm == pytest.approx(3.0)
    assert u1.below_board_mm == pytest.approx(0.0)
    assert u1.side == "top"

    x1 = parts["X1"]
    assert x1.height_unknown
    assert x1.height_mm is None
    assert x1.height_source is None
    assert x1.side == "bottom"


def test_step_below_board_protrusion(tmp_path: Path):
    """THT-style model dipping below the seating plane reports below_board_mm."""
    step = tmp_path / "tht.step"
    step.write_text(_synth_step(
        _STEP_HEADER_MM, [(-2.0, -2.0, -2.5), (2.0, 2.0, 4.0)]))
    pcb = _write_synth_pcb(tmp_path, "${KIPRJMOD}/tht.step")
    u1 = {p.ref: p for p in part_heights(pcb)}["U1"]
    assert u1.height_mm == pytest.approx(4.0)
    assert u1.below_board_mm == pytest.approx(2.5)


def test_step_model_rotation_from_block(tmp_path: Path):
    """A Y-up STEP + the UL rotate block lands the height on board-z."""
    step = tmp_path / "yup.step"
    step.write_text(_synth_step(
        _STEP_HEADER_MM, [(-1.0, 0.0, -1.0), (1.0, 1.7, 1.0)]))   # y-up, h=1.7
    pcb = _write_synth_pcb(tmp_path, "${KIPRJMOD}/yup.step", rot_x=-90)
    u1 = {p.ref: p for p in part_heights(pcb)}["U1"]
    assert u1.height_source == "step"
    assert u1.height_mm == pytest.approx(1.7)


def test_generated_wrl_height(tmp_path: Path):
    geom = rectangular_body(
        body_length_mm=4.0, body_width_mm=3.0, body_height_mm=2.0,
        standoff_mm=0.1)
    write_wrl(geom, tmp_path / "body.wrl")
    pcb = _write_synth_pcb(tmp_path, "${KIPRJMOD}/body.wrl")
    u1 = {p.ref: p for p in part_heights(pcb)}["U1"]
    assert u1.height_source == "generated"
    assert not u1.height_unknown
    # bodies.py puts the body bottom at standoff, top at standoff + height.
    assert u1.height_mm == pytest.approx(2.1)


def test_missing_model_falls_to_heuristic_with_note(tmp_path: Path):
    pcb = tmp_path / "board.kicad_pcb"
    pcb.write_text(_SYNTH_PCB.format(
        model_path="${KIPRJMOD}/nonexistent.step", rot_x=0, offset_z=0
    ).replace('"Test:WithModel"', '"Resistor_SMD:R_0603_1608Metric"'))
    u1 = {p.ref: p for p in part_heights(pcb)}["U1"]
    assert u1.height_source == "heuristic"
    assert u1.height_mm == pytest.approx(0.55)
    assert not u1.height_unknown
    assert any("not on disk" in n for n in u1.notes)


def test_footprint_records_world_bbox(tmp_path: Path):
    pcb = _write_synth_pcb(tmp_path, "${KIPRJMOD}/none.step")
    recs = {r.ref: r for r in iter_pcb_footprints(pcb)}
    u1 = recs["U1"]
    # Pads at (-1,0) and (1,0), each 1x1 → local bbox (-1.5,-0.5,1.5,0.5)
    # at (100,50), rot 0.
    assert u1.world_bbox() == pytest.approx((98.5, 49.5, 101.5, 50.5))
    x1 = recs["X1"]
    # Single 2x1 pad, footprint rotated 90° → world extents swap to 1x2. The
    # pad carries the footprint's angle, as KiCad writes it: a board file's pad
    # angle is absolute (SR-3442). The fixture had no angle on it, which is a pad
    # lying 2x1 on the board; the old reading turned it anyway (SR-3460).
    bx = x1.world_bbox()
    assert (bx[2] - bx[0], bx[3] - bx[1]) == pytest.approx((1.0, 2.0))


def test_height_report_shape(tmp_path: Path):
    step = tmp_path / "body.step"
    step.write_text(_synth_step(
        _STEP_HEADER_MM, [(0.0, 0.0, 0.0), (1.0, 1.0, 2.2)]))
    pcb = _write_synth_pcb(tmp_path, "${KIPRJMOD}/body.step")
    r = height_report(pcb)
    assert r["part_count"] == 2
    assert r["by_source"] == {"step": 1, "unknown": 1}
    assert r["unknown_refs"] == ["X1"]
    assert r["measured_refs"] == ["U1"]
    assert r["max_height_top_mm"] == pytest.approx(2.2)
    assert r["max_height_bottom_mm"] is None
    by_ref = {p["ref"]: p for p in r["parts"]}
    assert by_ref["U1"]["height_source"] == "step"
    assert by_ref["X1"]["height_unknown"] is True


def test_emitted_board_all_heuristic(tmp_path: Path):
    """A build_pcb board with catalog footprints always resolves a height:
    measured from the referenced bundled STEP where a KiCad 3dmodels install
    exists (SR-318 — emitted footprints now carry ``(model …)`` refs), else
    derived from the family table — data-only, never unknown."""
    from kicad_mcp.authoring import build_pcb
    from kicad_mcp.threed.index import detect_kicad_3dmodel_dir

    spec = {
        "parts": [
            {"ref": "R1", "value": "R", "footprint": "0603", "at_mm": [100, 50]},
            {"ref": "C1", "value": "C", "footprint": "0603",
             "at_mm": [104, 50], "layer": "B.Cu"},
        ],
        "nets": [
            {"name": "SIG", "nodes": [["R1", "1"], ["C1", "1"]]},
            {"name": "GND", "nodes": [["R1", "2"], ["C1", "2"]]},
        ],
        "board": {"size_mm": [20, 10], "origin_mm": [95, 45]},
    }
    out = tmp_path / "b.kicad_pcb"
    build_pcb(spec, out)
    parts = part_heights(out)
    assert len(parts) == 2
    has_models = detect_kicad_3dmodel_dir() is not None
    # The heuristic family table deliberately splits R from C: an 0603 chip
    # resistor maxes at 0.55 mm while an 0603 MLCC maxes at ~0.9 mm (thick
    # X5R/X7R bodies, e.g. Murata GRM188 0.8±0.1) — see _CHIP_R_MM/_CHIP_C_MM
    # in kicad_mcp/threed/heights.py. The old blanket 0.55 expectation only
    # ever passed on runners WITH a 3dmodels install (step branch); the first
    # heuristic-branch runner exposed it (SR-513).
    heuristic_mm = {"R1": 0.55, "C1": 0.9}
    for p in parts:
        assert not p.height_unknown
        if has_models:
            # Emitted (model) ref resolved against the installed library —
            # measured 0603 chip bodies land well under 1.5 mm.
            assert p.height_source == "step"
            assert 0.2 <= p.height_mm <= 1.5
        else:
            assert p.height_source == "heuristic"
            assert p.height_mm == pytest.approx(heuristic_mm[p.ref])
    sides = {p.ref: p.side for p in parts}
    assert sides == {"R1": "top", "C1": "bottom"}
