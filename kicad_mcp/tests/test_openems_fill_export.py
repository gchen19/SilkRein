"""Issue SR-712, exporter half — pours are exported from their FILL.

``_Zone.fills`` is the copper KiCad's filler produced: clearance carve-outs,
keepout voids, anti-pads, thermal reliefs, islands. The outline path
reconstructed each of those approximately; fill mode draws the fill exactly
and turns the reconstructions into mesh-line hints. These tests pin:

* the mode decision — fill when the board has fills and none is stale,
  outline otherwise, loudly;
* that the forced-line set is the outline path's (the measured reason fill
  vertices must NOT be forced: tens of thousands of lines per axis);
* that the reconstructions are not drawn in fill mode;
* the staleness detector's via check — every ``examples/phase_7c_openems``
  board carries a SYNTHETIC ``filled_polygon`` equal to its outline, and on
  ``via_transition`` that fill has no anti-pad hole, so trusting it shorts
  the signal via to the planes. Tracks and pads never saw that; vias do.
* the SR-662 keepout, subsumed: on the asset-tag antenna board fill mode puts
  no ground copper inside ``ANTENNA_KEEPOUT`` without ``honor_copper_keepouts``.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.analysis.pdn import _parse_pcb, detect_stale_fills
from kicad_mcp.openems import export_to_csxcad
from kicad_mcp.openems.export import (
    _clip_pcb_to_region,
    _point_in_polygon,
    _resolve_pour_geometry,
)
from tests.conftest import requires_openems_bindings

#: SR-1177 — the shared bindings gate. This was a module-local
#: ``pytest.mark.skipif(not <bindings>, …)``, and a ``skipif`` can only ever
#: *skip*: on a runner that is supposed to carry CSXCAD these tests vanished
#: silently and the lane read green. Absence is now a hard FAILURE under
#: ``KICAD_MCP_OPENEMS_REQUIRED=1`` (SR-1112's convention).
requires_openems = requires_openems_bindings

_HERE = Path(__file__).resolve().parent
_FIXTURES = _HERE.parent / "examples" / "phase_7c_openems"
_ANTENNA = (_HERE.parents[1] / "experiments" / "asset_tag_ble_2026-07-25"
            / "boards" / "tag_pcb_antenna" / "tag_pcb_antenna.kicad_pcb")
_SOLAR = _HERE.parents[1] / "solar_charger" / "solar_charger.kicad_pcb"
_BQ = (_HERE / "datasets" / "hand_authored_references" / "bq25622"
       / "good_placement.kicad_pcb")


def _rect(x0, y0, x1, y1):
    return (f"(xy {x0} {y0}) (xy {x1} {y0}) (xy {x1} {y1}) (xy {x0} {y1})")


def _board(tmp_path: Path, *, fills: bool = True, stale_via: bool = False,
           keepout: bool = True) -> Path:
    """2-layer board: a GND pour with a 0.25 mm-clearance hole round a SIG
    trace (F.Cu), a SIG via, a rule area in one corner. With ``fills`` the
    GND zone carries a ``filled_polygon`` per layer that already omits the
    trace corridor, the via anti-pad and the keepout; ``stale_via`` instead
    writes a fill that covers the via (the synthetic-fill trap)."""
    # The via anti-pad: a hole at (10, 10), r=0.45 as a square, fractured
    # into the ring by a slit up to the top edge the way KiCad does.
    hole = ("(xy 10 14) (xy 10 10.45) (xy 10.45 10.45) (xy 10.45 9.55) "
            "(xy 9.55 9.55) (xy 9.55 10.45) (xy 10 10.45) (xy 10 14) ")
    # Fill on F.Cu: the 20×14 pour minus the 0–5 × 0–5 keepout corner (a
    # slit along x=5), minus a 1.1-wide corridor around the trace
    # (y 6.7–7.8, which splits the ring so the upper part carries the hole).
    f_cu = ("(xy 0 5) (xy 5 5) (xy 5 0) (xy 20 0) (xy 20 6.7) (xy 0 6.7) "
            "(xy 0 7.8) (xy 20 7.8) (xy 20 14) " + hole + "(xy 0 14)")
    # Fill on B.Cu: same minus the corridor (no trace there). ``stale_via``
    # writes it WITHOUT the hole — the synthetic-fill trap.
    if stale_via:
        b_cu = "(xy 0 5) (xy 5 5) (xy 5 0) (xy 20 0) (xy 20 14) (xy 0 14)"
    else:
        b_cu = ("(xy 0 5) (xy 5 5) (xy 5 0) (xy 20 0) (xy 20 14) " + hole
                + "(xy 0 14)")
    fill_blocks = (
        f'\t\t(filled_polygon (layer "F.Cu") (pts {f_cu}))\n'
        f'\t\t(filled_polygon (layer "B.Cu") (pts {b_cu}))\n'
    ) if fills else ""
    ko = (
        '\t(zone (net 0) (net_name "") (layers "F.Cu" "B.Cu") '
        '(name "ANTENNA_KEEPOUT")\n'
        '\t\t(keepout (tracks not_allowed) (vias not_allowed) '
        '(pads allowed) (copperpour not_allowed) (footprints allowed))\n'
        f'\t\t(polygon (pts {_rect(0, 0, 5, 5)})))\n'
    ) if keepout else ""
    text = f"""(kicad_pcb (version 20241229) (generator "pcbnew")
\t(general (thickness 1.6))
\t(layers (0 "F.Cu" signal) (31 "B.Cu" signal))
\t(setup (stackup
\t\t(layer "F.Cu" (type "copper") (thickness 0.035))
\t\t(layer "dielectric 1" (type "core") (thickness 1.53) (material "FR4") (epsilon_r 4.4))
\t\t(layer "B.Cu" (type "copper") (thickness 0.035))))
\t(net 0 "")
\t(net 1 "GND")
\t(net 2 "SIG")
\t(segment (start 2 7.25) (end 18 7.25) (width 0.6) (layer "F.Cu") (net 2))
\t(via (at 10 10) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net 2))
\t(zone (net 1) (net_name "GND") (layers "F.Cu" "B.Cu") (name "GND")
\t\t(connect_pads (clearance 0.25))
\t\t(polygon (pts {_rect(0, 0, 20, 14)}))
{fill_blocks}\t)
{ko})
"""
    p = tmp_path / "fill.kicad_pcb"
    p.write_text(text)
    return p


# --- the mode decision ------------------------------------------------------

def test_auto_takes_the_fill_when_the_board_has_one(tmp_path):
    pcb = _parse_pcb(_board(tmp_path))
    warnings: list[str] = []
    use_fill, census = _resolve_pour_geometry(pcb, "auto", warnings)
    assert use_fill is True
    assert census["mode"] == "fill"
    assert census["zones_with_fills"] == 1
    assert census["fill_islands"] == 2
    assert census["stale_fills"] == []
    assert warnings == []


def test_auto_falls_back_to_the_outline_without_fills_and_says_why(tmp_path):
    pcb = _parse_pcb(_board(tmp_path, fills=False))
    use_fill, census = _resolve_pour_geometry(pcb, "auto", [])
    assert use_fill is False
    assert census["mode"] == "outline"
    assert "no filled_polygon" in census["reason"]


def test_a_stale_fill_drops_the_board_to_the_outline_loudly(tmp_path):
    """The via sits inside the B.Cu fill with no anti-pad hole: trusting that
    fill shorts SIG to GND in the model. ``auto`` refuses it and names the
    copper that proves it stale."""
    pcb = _parse_pcb(_board(tmp_path, stale_via=True))
    warnings: list[str] = []
    use_fill, census = _resolve_pour_geometry(pcb, "auto", warnings)
    assert use_fill is False
    assert census["mode"] == "outline" and census["reason"] == "stale fill"
    assert census["stale_fills"] and census["stale_fills"][0]["kind"] == "via"
    assert any("STALE" in w and "OUTLINE" in w for w in warnings)


def test_requested_modes_are_honoured_or_refused(tmp_path):
    with_fills = _parse_pcb(_board(tmp_path))
    assert _resolve_pour_geometry(with_fills, "outline", [])[0] is False
    assert _resolve_pour_geometry(with_fills, "fill", [])[0] is True
    without = _parse_pcb(_board(tmp_path, fills=False))
    with pytest.raises(ValueError, match="no zone on this board carries"):
        _resolve_pour_geometry(without, "fill", [])
    with pytest.raises(ValueError, match="pour_geometry='solid'"):
        _resolve_pour_geometry(with_fills, "solid", [])


def test_fill_mode_on_a_stale_board_is_allowed_but_flagged(tmp_path):
    pcb = _parse_pcb(_board(tmp_path, stale_via=True))
    warnings: list[str] = []
    use_fill, _census = _resolve_pour_geometry(pcb, "fill", warnings)
    assert use_fill is True
    assert any("STALE" in w and "NOT the board's copper" in w
               for w in warnings)


# --- the stale detector sees vias --------------------------------------------

def test_the_stale_detector_flags_a_foreign_via_inside_a_fill(tmp_path):
    rows = detect_stale_fills(_parse_pcb(_board(tmp_path, stale_via=True)))
    assert [r["kind"] for r in rows] == ["via"]
    assert rows[0]["net_id"] == 2 and rows[0]["layer"] == "B.Cu"
    # The honest fill has the hole, so the same via is not a hit.
    assert detect_stale_fills(_parse_pcb(_board(tmp_path))) == []


def test_every_phase_7c_fixture_fill_is_synthetic_and_via_transition_is_caught():
    """The trap, in the tree: every study fixture carries a ``filled_polygon``
    equal to its outline, written by the authoring emitter rather than the
    filler. Harmless where no foreign copper crosses the plane; on
    ``via_transition`` the signal via does, and only the via check sees it."""
    caught = {}
    for pcb_path in sorted(_FIXTURES.glob("*.kicad_pcb")):
        pcb = _parse_pcb(pcb_path)
        for z in pcb["zones"]:
            for polys in z.fills.values():
                for poly in polys:
                    assert set(poly) == set(z.outline), (
                        f"{pcb_path.name}: a fixture fill that is not its "
                        f"outline — update this test's premise")
        caught[pcb_path.stem] = [r["kind"] for r in detect_stale_fills(pcb)]
    assert caught["via_transition"] == ["via"], caught
    assert all(not v for k, v in caught.items() if k != "via_transition"), caught


# --- the export ------------------------------------------------------------

@requires_openems
def test_fill_mode_draws_the_fill_and_hints_the_reconstructions(tmp_path):
    p = _board(tmp_path)
    fill = export_to_csxcad(p)
    outline = export_to_csxcad(p, pour_geometry="outline")
    pg = fill.summary["pour_geometry"]
    assert pg["mode"] == "fill" and pg["drawn_fill_islands"] == 2
    assert fill.summary["pour_polys"] == 2
    # Nothing reconstructed in fill mode: the fill already has the gap, the
    # hole and the keepout void.
    assert fill.summary["track_carves"] == 0
    assert fill.summary["via_antipads"] == 0
    assert fill.summary["keepout_carves"] == 0
    assert pg["carve_hints"] == (outline.summary["track_carves"]
                                 + outline.summary["via_antipads"])
    assert outline.summary["track_carves"] == 1
    assert outline.summary["via_antipads"] == 2      # one per pierced layer
    assert outline.summary["pour_geometry"]["mode"] == "outline"


@requires_openems
def test_fill_mode_forces_the_outline_paths_lines_not_fill_vertices(tmp_path):
    """The measured policy: same forced-line set as the outline path plus
    the keepout boundary (a real copper edge the outline path only knew
    about under ``honor_copper_keepouts``). The fill's own vertices — the
    slit at x=5, the anti-pad square — are NOT forced."""
    p = _board(tmp_path)
    fill = export_to_csxcad(p)
    outline_ko = export_to_csxcad(p, pour_geometry="outline",
                                  honor_copper_keepouts=True)
    assert fill.metal_edges_x == outline_ko.metal_edges_x
    assert fill.metal_edges_y == outline_ko.metal_edges_y
    assert 9.55 not in fill.metal_edges_x       # anti-pad square, not forced
    assert 10.45 not in fill.metal_edges_y


@requires_openems
def test_fill_mode_subsumes_the_keepout_and_stops_warning(tmp_path):
    fill = export_to_csxcad(_board(tmp_path))
    assert not any("IGNORED" in w for w in fill.warnings)
    census = fill.summary["keepout_census"]
    assert census and census[0]["source"] == "fill"
    assert 5.0 in fill.metal_edges_x and 5.0 in fill.metal_edges_y
    # The outline path still warns — it still fills the keepout with ground.
    outline = export_to_csxcad(_board(tmp_path), pour_geometry="outline")
    assert any("IGNORED" in w for w in outline.warnings)


@requires_openems
def test_a_stale_board_exports_on_the_outline_path_with_the_warning(tmp_path):
    m = export_to_csxcad(_board(tmp_path, stale_via=True))
    assert m.summary["pour_geometry"]["mode"] == "outline"
    assert m.summary["via_antipads"] == 2
    assert any("STALE" in w for w in m.warnings)


def test_region_crop_clips_every_island_and_keeps_a_voided_layer(tmp_path):
    pcb = _parse_pcb(_board(tmp_path))
    warnings: list[str] = []
    # A crop entirely inside the F.Cu trace corridor: the F.Cu fill has no
    # copper there (voided), the B.Cu fill does.
    cropped = _clip_pcb_to_region(pcb, (6.0, 6.8, 9.0, 7.7), warnings)
    (z,) = cropped["zones"]
    assert z.fills["F.Cu"] == [], "a voided layer stays voided, not solid"
    assert len(z.fills["B.Cu"]) == 1
    assert all(6.0 <= x <= 9.0 and 6.8 <= y <= 7.7
               for x, y in z.fills["B.Cu"][0])
    # And a crop that cuts the anti-pad square keeps the island's hole.
    cropped = _clip_pcb_to_region(pcb, (8.0, 8.0, 12.0, 12.0), warnings)
    (z,) = cropped["zones"]
    (island,) = z.fills["B.Cu"]
    assert not _point_in_polygon(10.0, 10.0, island)


# --- real boards ------------------------------------------------------------

@requires_openems
@pytest.mark.skipif(not _ANTENNA.exists(), reason="experiment board absent")
def test_the_antenna_boards_keepout_is_void_in_fill_mode_without_the_carve():
    """SR-662's measured case, without a solve: fill mode leaves NO ground
    copper inside ``ANTENNA_KEEPOUT`` on either layer with
    ``honor_copper_keepouts`` off. (The solver-side probe in the experiment
    record read 0.129 mm → metal on the outline path, 1.973 mm → no metal
    with the carve; the fill is what the carve was approximating.)"""
    m = export_to_csxcad(_ANTENNA)
    assert m.summary["pour_geometry"]["mode"] == "fill", m.summary
    assert m.summary["keepout_carves"] == 0
    assert not any("IGNORED" in w for w in m.warnings)
    pcb = _parse_pcb(_ANTENNA)
    (ko,) = [k for k in pcb["keepouts"] if k.blocks_copperpour]
    gnd = [z for z in pcb["zones"] if pcb["net_names"].get(z.net_id) == "GND"]
    xs = [x for x, _ in ko.outline]
    ys = [y for _, y in ko.outline]
    probes = [(min(xs) + (max(xs) - min(xs)) * i / 12,
               min(ys) + (max(ys) - min(ys)) * j / 12)
              for i in range(1, 12) for j in range(1, 12)]
    probes = [pt for pt in probes if _point_in_polygon(*pt, ko.outline)]
    assert len(probes) > 50
    for layer in ko.layers:
        in_fill = sum(any(_point_in_polygon(x, y, poly) for z in gnd
                          for poly in z.fills.get(layer, []))
                      for x, y in probes)
        in_outline = sum(any(_point_in_polygon(x, y, z.outline) for z in gnd
                             if layer in z.layers) for x, y in probes)
        assert in_fill == 0, (layer, in_fill)
        assert in_outline == len(probes), "the outline path fills it solid"


@requires_openems
def test_every_phase_7c_fixture_exports_the_same_mesh_lines_in_both_modes():
    """The non-regression the whole policy rests on: every validated study
    fixture's forced-line set is identical in fill and outline mode (their
    fills ARE their outlines, and fill vertices are not forced)."""
    for pcb_path in sorted(_FIXTURES.glob("*.kicad_pcb")):
        fill = export_to_csxcad(pcb_path)
        outline = export_to_csxcad(pcb_path, pour_geometry="outline")
        assert fill.metal_edges_x == outline.metal_edges_x, pcb_path.name
        assert fill.metal_edges_y == outline.metal_edges_y, pcb_path.name
        assert fill.summary["pour_polys"] == outline.summary["pour_polys"], (
            pcb_path.name)


@requires_openems
@pytest.mark.skipif(not _SOLAR.exists(), reason="solar_charger absent")
def test_solar_charger_exports_its_fill_and_its_mesh_does_not_grow():
    """The testbed: 42 islands / 44 733 vertices drawn as geometry, and the
    forced-line set is the outline path's — not ~3 lines per vertex."""
    fill = export_to_csxcad(_SOLAR)
    pg = fill.summary["pour_geometry"]
    stale = detect_stale_fills(_parse_pcb(_SOLAR))
    assert pg["mode"] == ("outline" if stale else "fill"), (pg, stale[:2])
    assert not stale, (
        "solar_charger's fills are stale again — refill (KiCadCli."
        "refill_zones) and transplant the filled_polygon blocks; the K10 "
        "refill also rewrites the file format, which must not be committed")
    assert pg["drawn_fill_vertices"] > 30_000
    outline = export_to_csxcad(_SOLAR, pour_geometry="outline")
    # The same lines, to the last bit but one: a line that lands within
    # 1e-7 mm of a fill vertex is drawn ON it (SR-3335), and the outline path
    # draws no fill vertex (one such line on this board, x = 119.225).
    for got, want in ((fill.metal_edges_x, outline.metal_edges_x),
                      (fill.metal_edges_y, outline.metal_edges_y)):
        assert len(got) == len(want)
        assert got == pytest.approx(want, abs=1e-7, rel=0)
    assert fill.summary["track_carves"] == 0 and fill.summary["via_antipads"] == 0
    assert pg["carve_hints"] == (outline.summary["track_carves"]
                                 + outline.summary["via_antipads"])
