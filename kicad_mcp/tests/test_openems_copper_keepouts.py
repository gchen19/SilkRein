"""Issue SR-662 — a copper-pour keepout must remove copper from the FDTD model.

Pours are exported as their OUTLINE extruded solid. A rule area that bars
`copperpour` does not change that outline — only the board's `filled_polygon`
records where the copper actually stopped. So a board whose ground plane is
cleared away from a PCB antenna used to export with ground plane directly under
and around the radiator: shorted out in the model while the real board radiates.

Measured on `experiments/asset_tag_ble_2026-07-25/boards/tag_pcb_antenna`
against the solver's own `debug_PEC` metal dump (nearest F.Cu PEC point to a
probe deep inside the ANTENNA_KEEPOUT, radiator excluded):

    honor_copper_keepouts=False   0.129 mm  -> metal
    honor_copper_keepouts=True    1.973 mm  -> no metal

with the mid-plane ground control unchanged at 0.083 mm in both. That probe
needs a 3.7 M-cell setup solve, so it lives in the experiment record; these
tests pin the parse, the carve accounting and — the part that actually protects
a future reader — the warning on the default path.
"""
from __future__ import annotations

from pathlib import Path

from kicad_mcp.analysis.pdn import _parse_pcb
from kicad_mcp.openems import export_to_csxcad
from tests.conftest import requires_openems_bindings

#: SR-1177 — the shared bindings gate. This was a module-local
#: ``pytest.mark.skipif(not <bindings>, …)``, and a ``skipif`` can only ever
#: *skip*: on a runner that is supposed to carry CSXCAD these tests vanished
#: silently and the lane read green. Absence is now a hard FAILURE under
#: ``KICAD_MCP_OPENEMS_REQUIRED=1`` (SR-1112's convention).
requires_openems = requires_openems_bindings

# A whole-board GND pour on both layers, with a rule area barring copper from
# one corner and a copper polygon (an antenna radiator) drawn inside it.
_BOARD = """(kicad_pcb (version 20241229) (generator "t") (general (thickness 1.6))
\t(paper "A4")
\t(layers (0 "F.Cu" signal) (31 "B.Cu" signal) (44 "Edge.Cuts" user))
\t(net 0 "") (net 1 "RF_ANT") (net 2 "GND")
\t(segment (start 24 10) (end 14 10) (width 0.9) (layer "F.Cu") (net 1)
\t\t(uuid "00000000-0000-0000-0000-000000000001"))
\t(zone (net 2) (net_name "GND") (layer "F.Cu")
\t\t(uuid "00000000-0000-0000-0000-000000000002")
\t\t(connect_pads (clearance 0.2))
\t\t(polygon (pts (xy 0 0) (xy 40 0) (xy 40 30) (xy 0 30))))
\t(zone (net 2) (net_name "GND") (layer "B.Cu")
\t\t(uuid "00000000-0000-0000-0000-000000000003")
\t\t(connect_pads (clearance 0.2))
\t\t(polygon (pts (xy 0 0) (xy 40 0) (xy 40 30) (xy 0 30))))
\t(zone (net 0) (net_name "") (layers "F.Cu" "B.Cu")
\t\t(uuid "00000000-0000-0000-0000-000000000004")
\t\t(name "ANTENNA_KEEPOUT")
\t\t(keepout (tracks not_allowed) (vias not_allowed) (pads allowed)
\t\t\t(copperpour not_allowed) (footprints allowed))
\t\t(polygon (pts (xy 0 0) (xy 18 0) (xy 18 14) (xy 0 14))))
\t(footprint "RF:Ant" (layer "F.Cu") (at 14 10)
\t\t(property "Reference" "E1" (at 0 0 0) (layer "F.SilkS")
\t\t\t(uuid "00000000-0000-0000-0000-000000000005"))
\t\t(fp_poly (pts (xy 0 0) (xy -10 0) (xy -10 -4) (xy 0 -4))
\t\t\t(stroke (width 0) (type solid)) (fill yes) (layer "F.Cu")
\t\t\t(uuid "00000000-0000-0000-0000-000000000006"))
\t)
)
"""


def _board(tmp_path: Path) -> Path:
    pcb = tmp_path / "keepout.kicad_pcb"
    pcb.write_text(_BOARD)
    return pcb


def test_parse_reads_keepout_rule_area(tmp_path):
    kos = _parse_pcb(_board(tmp_path))["keepouts"]
    assert len(kos) == 1
    ko = kos[0]
    assert ko.name == "ANTENNA_KEEPOUT"
    assert sorted(ko.layers) == ["B.Cu", "F.Cu"]
    assert (ko.blocks_copperpour, ko.blocks_tracks, ko.blocks_vias) == (
        True, True, True)


def test_keepout_is_not_mistaken_for_a_pour(tmp_path):
    """A rule area carries no net; it must not enter `zones` as copper."""
    pcb = _parse_pcb(_board(tmp_path))
    names = {pcb["net_names"].get(z.net_id) for z in pcb["zones"]}
    assert names == {"GND"}


@requires_openems
def test_default_path_warns_that_keepouts_are_ignored(tmp_path):
    """Silence is the failure mode: a model that fills a keepout with ground
    must say so, because the board it claims to represent does not."""
    m = export_to_csxcad(_board(tmp_path))
    assert m.summary["keepout_carves"] == 0
    assert any("ANTENNA_KEEPOUT" in w and "IGNORED" in w for w in m.warnings)


@requires_openems
def test_honoring_keepouts_carves_every_barred_layer(tmp_path):
    m = export_to_csxcad(_board(tmp_path), honor_copper_keepouts=True)
    # One carve per barred copper layer.
    assert m.summary["keepout_carves"] == 2
    census = m.summary["keepout_census"]
    assert census[0]["name"] == "ANTENNA_KEEPOUT"
    assert census[0]["bbox_mm"] == [0.0, 0.0, 18.0, 14.0]
    assert not any("IGNORED" in w for w in m.warnings)
    # The radiator is still there — copper drawn inside a keepout is drawn on
    # purpose, and the carve must not take it with the pour.
    assert m.summary["graphic_polys"] == 1


@requires_openems
def test_keepout_edges_reach_the_mesher(tmp_path):
    """The carve boundary is a metal edge in every practical sense — the pour
    stops there — so it must force mesh lines, or the ground clearance that
    makes an antenna radiate gets averaged away."""
    m = export_to_csxcad(_board(tmp_path), honor_copper_keepouts=True)
    assert 18.0 in m.metal_edges_x
    assert 14.0 in m.metal_edges_y
