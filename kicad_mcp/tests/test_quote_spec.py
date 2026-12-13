"""Issue SR-259: QuoteSpec — normalized fab-quote input extraction.

Validates:
  * BoardSpec → QuoteSpec round-trip on 2/4/6-layer boards (profile floors,
    stackup thickness, copper weights, finish normalization).
  * polygon outlines get shoelace area + bbox dims.
  * routed-.kicad_pcb extraction (phase17 fixture + solar_charger when
    present) matches the file's layer table / outline / via list.
  * microvia detection from via flags and sub-mechanical drills.
  * override plumbing + input validation.

No network, no KiCad install, no IPC — pure file parsing.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.authoring.board_spec import BoardSpec, MountingHole
from kicad_mcp.quoting import (
    QuoteSpec,
    quote_spec_from_board_spec,
    quote_spec_from_pcb,
)

_REPO = Path(__file__).resolve().parents[2]
_PHASE17_PCB = (Path(__file__).parent / "datasets" / "phase17_tps61235"
                / "recipe.routed.kicad_pcb")
_SOLAR_PCB = _REPO / "solar_charger" / "solar_charger.kicad_pcb"


# --- BoardSpec → QuoteSpec --------------------------------------------------


def test_board_spec_2layer_roundtrip():
    board = BoardSpec(layers=2, size_mm=(50.0, 40.0),
                      fab_profile="jlcpcb_2layer")
    spec = quote_spec_from_board_spec(board, quantity=10)

    assert spec.source == "board_spec"
    assert spec.quantity == 10
    assert spec.layers == 2
    assert spec.board_width_mm == 50.0
    assert spec.board_height_mm == 40.0
    assert spec.area_mm2 == pytest.approx(2000.0)
    # jlcpcb 2-layer default stack sums to 1.6 mm.
    assert spec.thickness_mm == pytest.approx(1.6, abs=0.01)
    assert spec.outer_copper_oz == 1.0
    assert spec.inner_copper_oz is None
    # Legacy "None" finish quotes as baseline HASL, with a warning.
    assert spec.surface_finish == "HASL"
    assert any("HASL" in w for w in spec.warnings)
    # Profile floors surface as the promised minimum geometry.
    assert spec.min_track_mm == pytest.approx(0.127)
    assert spec.min_space_mm == pytest.approx(0.127)
    assert spec.min_drill_mm == pytest.approx(0.30)
    assert spec.has_microvia is False
    assert spec.via_count is None
    assert spec.drill_hits is None


def test_board_spec_4layer_copper_and_finish():
    board = BoardSpec(layers=4, size_mm=(80.0, 60.0),
                      fab_profile="jlcpcb_4layer",
                      copper_weight_oz=2.0, inner_copper_weight_oz=0.5,
                      surface_finish="ENIG", controlled_impedance=True)
    spec = quote_spec_from_board_spec(board, quantity=25)

    assert spec.layers == 4
    assert spec.outer_copper_oz == 2.0
    assert spec.inner_copper_oz == 0.5
    assert spec.surface_finish == "ENIG"
    assert spec.controlled_impedance is True
    # Explicit finish → no HASL-fallback warning.
    assert not any("HASL" in w for w in spec.warnings)


def test_board_spec_6layer_thickness_target():
    board = BoardSpec(layers=6, size_mm=(30.0, 30.0),
                      fab_profile="jlcpcb_6layer",
                      target_thickness_mm=1.2)
    spec = quote_spec_from_board_spec(board, quantity=5)
    assert spec.layers == 6
    assert spec.thickness_mm == pytest.approx(1.2)
    # SR-2553: the profile's default is the published JLC06161H-3313, whose
    # inner copper is 0.5 oz (JLCPCB's default), not the profile-wide 1 oz.
    assert spec.inner_copper_oz == 0.5


def test_board_spec_polygon_outline_shoelace():
    # L-shape: 20x20 square minus a 10x10 corner = 300 mm².
    poly = [(0, 0), (20, 0), (20, 10), (10, 10), (10, 20), (0, 20)]
    board = BoardSpec(layers=2, outline_polygon=poly)
    spec = quote_spec_from_board_spec(board, quantity=1)
    assert spec.board_width_mm == 20.0
    assert spec.board_height_mm == 20.0
    assert spec.area_mm2 == pytest.approx(300.0)


def test_board_spec_mounting_holes_count_as_drills():
    board = BoardSpec(layers=2, size_mm=(50.0, 40.0), mounting_holes=[
        MountingHole(at_mm=(5.0, 5.0), diameter_mm=3.2),
        MountingHole(at_mm=(45.0, 5.0), diameter_mm=3.2),
        MountingHole(at_mm=(5.0, 35.0), diameter_mm=2.2),
    ])
    spec = quote_spec_from_board_spec(board, quantity=1)
    assert spec.drill_hits == 3
    assert spec.distinct_drill_sizes == 2


def test_board_spec_no_outline_raises_without_overrides():
    board = BoardSpec(layers=2)
    with pytest.raises(ValueError, match="size_mm"):
        quote_spec_from_board_spec(board, quantity=1)
    spec = quote_spec_from_board_spec(
        board, quantity=1, board_width_mm=25.0, board_height_mm=25.0)
    assert spec.area_mm2 == pytest.approx(625.0)


def test_overrides_and_validation():
    board = BoardSpec(layers=2, size_mm=(50.0, 40.0))
    spec = quote_spec_from_board_spec(
        board, quantity=1, solder_mask_color="black", has_microvia=True)
    assert spec.solder_mask_color == "black"
    assert spec.has_microvia is True

    with pytest.raises(TypeError, match="unknown QuoteSpec override"):
        quote_spec_from_board_spec(board, quantity=1, not_a_field=1)
    with pytest.raises(ValueError, match="quantity"):
        quote_spec_from_board_spec(board, quantity=0)


def test_to_dict_json_friendly():
    import json

    board = BoardSpec(layers=4, size_mm=(80.0, 60.0),
                      fab_profile="jlcpcb_4layer")
    d = quote_spec_from_board_spec(board, quantity=10).to_dict()
    json.dumps(d)   # must not raise
    assert d["layers"] == 4
    assert d["source"] == "board_spec"


# --- routed .kicad_pcb → QuoteSpec -------------------------------------------


def test_routed_pcb_phase17_fixture():
    spec = quote_spec_from_pcb(_PHASE17_PCB, quantity=10)

    assert spec.source == "routed_pcb"
    assert spec.layers == 4
    # gr_rect outline: (135.7793, 88.7858) → (161.2208, 121.2142).
    assert spec.board_width_mm == pytest.approx(25.44, abs=0.01)
    assert spec.board_height_mm == pytest.approx(32.43, abs=0.01)
    assert spec.area_mm2 == pytest.approx(
        spec.board_width_mm * spec.board_height_mm, rel=1e-6)
    assert spec.thickness_mm == pytest.approx(1.58)
    assert spec.via_count == 40
    assert spec.drill_hits is not None and spec.drill_hits >= spec.via_count
    assert spec.distinct_drill_sizes >= 1
    assert spec.min_drill_mm == pytest.approx(0.3)
    assert spec.has_microvia is False
    assert spec.min_track_mm is not None and spec.min_track_mm > 0
    # copper_finish "None" in the file quotes as baseline HASL.
    assert spec.surface_finish == "HASL"


@pytest.mark.skipif(not _SOLAR_PCB.is_file(),
                    reason="solar_charger source not present")
def test_routed_pcb_solar_charger():
    spec = quote_spec_from_pcb(_SOLAR_PCB, quantity=10)
    assert spec.layers == 4
    # 266 before SR-559; the +5V reroute off the In2.Cu reference plane added the
    # one via that drops it from the plane onto B.Cu at (143.95, 110.0).
    # SR-2751 removed the +3V0 via at (142.6, 106.2): its In2.Cu run is gone.
    assert spec.via_count == 266
    assert spec.thickness_mm == pytest.approx(1.6)
    assert spec.board_width_mm > 10
    assert spec.board_height_mm > 10
    assert spec.drill_hits > spec.via_count   # board has TH parts
    assert spec.outer_copper_oz == pytest.approx(1.0)
    assert spec.inner_copper_oz == pytest.approx(1.0)


_MICROVIA_PCB = """\
(kicad_pcb (version 20241229) (generator "test")
  (general (thickness 1.6))
  (layers
    (0 "F.Cu" signal)
    (4 "In1.Cu" signal)
    (6 "In2.Cu" signal)
    (2 "B.Cu" signal)
    (25 "Edge.Cuts" user)
  )
  (gr_rect (start 0 0) (end 10 10) (layer "Edge.Cuts"))
  (via micro (at 2 2) (size 0.2) (drill 0.1) (layers "F.Cu" "In1.Cu") (net 0))
  (via (at 5 5) (size 0.45) (drill 0.3) (layers "F.Cu" "B.Cu") (net 0))
)
"""


def test_microvia_flag_from_via_tag(tmp_path):
    pcb = tmp_path / "hdi.kicad_pcb"
    pcb.write_text(_MICROVIA_PCB)
    spec = quote_spec_from_pcb(pcb, quantity=5)
    assert spec.has_microvia is True
    assert spec.via_count == 2
    assert spec.min_drill_mm == pytest.approx(0.1)
    assert spec.board_width_mm == pytest.approx(10.0)


def test_microvia_flag_from_small_drill(tmp_path):
    # No micro/blind tag, but a 0.15 mm drill is below the 0.30 mechanical
    # floor → HDI tier.
    text = _MICROVIA_PCB.replace(
        "(via micro (at 2 2) (size 0.2) (drill 0.1)",
        "(via (at 2 2) (size 0.3) (drill 0.15)")
    pcb = tmp_path / "hdi2.kicad_pcb"
    pcb.write_text(text)
    spec = quote_spec_from_pcb(pcb, quantity=5)
    assert spec.has_microvia is True


def test_quote_spec_direct_validation():
    with pytest.raises(ValueError):
        QuoteSpec(quantity=1, board_width_mm=0.0, board_height_mm=10.0,
                  area_mm2=0.0)
