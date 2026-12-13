"""SR-3561 — the model pad readers SR-3531 left: copper boxes built at a pad's hole.

A pad whose drill carries ``(offset dx dy)`` keeps its position on the hole and
has its copper that far away (SR-3503). Since SR-3531 a catalog entry carries the
offset (``pad_shape_offsets``) and ``pad_offsets.copper_pads(entry)`` gives the
pads on their copper. The readers below still iterated ``entry["pads"]`` — the
positions — to build a copper box. SR-3561 listed them from reading the code;
each one is measured here against the emitted file read through
``silkroute.core.pad_rect.file_pad_rect`` (``tests/_pad_reader_oracle_3561.py``),
on both sides of the board, at the four quarter turns and at 30°.

Fixed (wrong by the whole offset before, 0 now):

* ``footprint_geom._envelope_raw_rect`` — the box the placer sizes a part by;
* ``footprint_geom.body_centre_offset`` — its pad-extent fallback, for a
  footprint that draws no courtyard;
* ``footprint_geom.pad_rect_world`` — a pad's own off-axis angle;
* ``outline._compute_pad_bbox`` — the box the board outline is drawn round;
* ``outline_fit._pad_rect_world`` — the rect (the centre stays the position);
* ``pin_order._pad_box``;
* ``hot_loop_escape`` — the IC-pad obstacles and the pad both escapes leave;
* ``bga_escape`` — a land's copper (its position stays the ball's);
* ``silk_labels._emit_pin_silk_labels`` — where a label is set off its pad;
* ``placement_suite.extract_poses`` — a part, not a footprint key;
* ``board_craft._land_corners``.

Shown fine, and left alone:

* ``footprint_geom._drawn_extent_corner_points`` (the drawn-courtyard trim):
  reads pads only of an entry no offset pad can be in;
* ``footprint_resolver.footprint_to_catalog_entry``: its entry is what its
  emitter writes, drill offset and trapezoid delta dropped by both;
* ``placement_channels._pad_side`` / ``_sides``: a pad's side of its package is
  read from its position, which is what keeps a pad with its column.

The hand-written fixtures always run. The stock rows are named KiCad 10
footprints; one that is not installed skips its row.
"""
from __future__ import annotations

import math

import pytest

from kicad_mcp.authoring.pcb import footprint_geom as geom
from kicad_mcp.authoring.pcb_writer import FOOTPRINT_CATALOG
from tests import _pad_reader_oracle_3561 as oracle
from tests.test_backside_footprint_flip_3506 import CHIRAL, FIXTURE
from tests.test_model_drill_offset_3531 import STOCK, _stock_param

TOL_MM = 1e-4                    # the emitter writes four decimals
LABEL_TOL_MM = 2e-4              # a label's (at …) and its pad are both rounded

BARE, GRID = oracle.BARE, oracle.GRID
PICO = "Module:RaspberryPi_Pico_SMD"        # the escape reads it as an area array
HLGA = "Sensor_Audio:ST_HLGA-6_3.76x4.72mm_P1.65mm"

_STOCK_IDS = [row[0] for row in STOCK] + [PICO]


def _stock_params():
    out = []
    for fp_id in _STOCK_IDS:
        param = _stock_param((fp_id, 0, 0.0))
        out.append(pytest.param(fp_id, id=param.id, marks=param.marks))
    return out


@pytest.fixture
def library(request, tmp_path, monkeypatch):
    """Point the footprint search at the library that holds ``fp_id``."""
    def use(fp_id: str) -> None:
        if fp_id == CHIRAL:
            monkeypatch.setenv("KICAD_FOOTPRINT_DIR", str(FIXTURE / "lib"))
        elif fp_id in (BARE, GRID):
            monkeypatch.setenv("KICAD_FOOTPRINT_DIR", oracle.write_bare_library(tmp_path))
    return use


def _rows(tmp_path, library, fp_id: str):
    library(fp_id)
    rows = oracle.build_rows(tmp_path, fp_id)
    # the comparison is about something: a pad of every part has copper off its hole
    assert all(any(p.moved for p in r.pads) for r in rows), fp_id
    return rows


def _check_readers(rows) -> None:
    assert oracle.err_envelope(rows) <= TOL_MM
    assert oracle.err_body_centre(rows) <= TOL_MM
    assert oracle.err_outline_bbox(rows) <= TOL_MM
    rect_err, centre_to_hole = oracle.err_outline_fit(rows)
    assert rect_err <= TOL_MM
    assert centre_to_hole <= TOL_MM          # the centre is still the pad's position
    assert oracle.err_pin_order_box(rows) <= TOL_MM
    assert oracle.err_pad_rect_world_oblique(rows) <= TOL_MM
    assert oracle.err_land_corners(rows) <= TOL_MM
    assert max(oracle.err_silk_label_gap(rows)) <= LABEL_TOL_MM
    assert max(oracle.err_bga_lands(rows)) <= TOL_MM


# --- the hand-written fixtures ------------------------------------------------------

@pytest.mark.parametrize("fp_id", [CHIRAL, BARE, GRID])
def test_every_listed_reader_boxes_a_fixtures_offset_pad_on_its_copper(tmp_path, library, fp_id):
    _check_readers(_rows(tmp_path, library, fp_id))


def test_the_grid_is_an_area_array_and_its_offset_lands_are_measured(tmp_path, library):
    """``err_bga_lands`` is 0 for a part the escape does not read as an array:
    the grid is one, on both paths, and B2 / D4 are among its lands."""
    from types import SimpleNamespace

    from kicad_mcp.authoring.pcb.bga_escape import _arrays_from_board, _arrays_from_circuit
    from kicad_mcp.authoring.pcb.placement_board import read_placed_board
    rows = _rows(tmp_path, library, GRID)
    row = next(r for r in rows if r.side == "back" and r.rot == 0)
    (from_circuit,) = _arrays_from_circuit(SimpleNamespace(parts=[row.part], nets=[]), {})
    (from_board,) = [a for a in _arrays_from_board(read_placed_board(row.pcb))
                     if a.ref == row.part.ref]
    for arr in (from_circuit, from_board):
        moved = {b.num: b for b in arr.balls if b.copper_local_at is not None}
        assert sorted(moved) == ["B2", "D4"]
        # the ball's position is untouched: the grid, the pitch and the via-in-pad
        # site are read from it (B2 is at column 2, row B; the back is stored mirrored)
        assert moved["B2"].local_at == pytest.approx((-0.8, 0.8))
        assert moved["B2"].copper_local_at == pytest.approx((-0.7, 0.75))
        assert all(b.copper_local_at is None for b in arr.balls if b.num not in moved)


def test_without_the_offsets_the_bare_fixture_is_the_whole_offset_out(tmp_path, library,
                                                                      monkeypatch):
    """The measurement behind the fix: hide the entry's offsets and every model
    reader is back on the holes — so the zeros above are not zeros on a pad
    that has no offset. Pad 2 is 0.5 mm out in x, pad 3 0.4 mm in y."""
    rows = _rows(tmp_path, library, BARE)
    monkeypatch.delitem(FOOTPRINT_CATALOG[BARE], "pad_shape_offsets")
    assert oracle.err_envelope(rows) == pytest.approx(0.5, abs=TOL_MM)
    assert oracle.err_body_centre(rows) == pytest.approx(math.hypot(0.25, 0.2), abs=TOL_MM)
    assert oracle.err_outline_bbox(rows) == pytest.approx(0.5, abs=TOL_MM)
    assert oracle.err_outline_fit(rows)[0] == pytest.approx(0.5, abs=TOL_MM)
    assert oracle.err_pin_order_box(rows) == pytest.approx(0.5, abs=TOL_MM)
    # a label 0.3 mm off the pad's box at its hole reaches the copper
    assert oracle.err_silk_label_gap(rows)[0] == pytest.approx(0.3, abs=LABEL_TOL_MM)
    assert oracle.err_silk_label_gap(rows)[1] <= LABEL_TOL_MM


def test_without_the_offsets_the_grids_lands_are_the_offset_out(tmp_path, library, monkeypatch):
    rows = _rows(tmp_path, library, GRID)
    monkeypatch.delitem(FOOTPRINT_CATALOG[GRID], "pad_shape_offsets")
    from_circuit, from_board = oracle.err_bga_lands(rows)
    # D4 is (-0.08, 0.12) off its position; the board path does not read the entry
    assert from_circuit == pytest.approx(math.hypot(0.08, 0.12), abs=TOL_MM)
    assert from_board <= TOL_MM


def test_the_board_readers_land_is_round_its_copper_not_its_position(tmp_path, library):
    """``board_craft._land_corners`` on the pads ``placement_board`` reads: the
    offset pads have ``copper_local_at`` off ``local_at`` and the corners are
    round the former."""
    from kicad_mcp.authoring.pcb.board_craft import _land_corners
    from kicad_mcp.authoring.pcb.placement_board import read_placed_board
    rows = _rows(tmp_path, library, BARE)
    part = read_placed_board(rows[0].pcb).parts[rows[0].part.ref]
    pad = next(p for p in part.pads if p.num == "3")
    assert pad.local_at == (0.0, 1.5)
    assert pad.copper_local_at == pytest.approx((0.3, 1.9))
    xs, ys = zip(*_land_corners(pad), strict=True)
    assert (min(xs), max(xs), min(ys), max(ys)) == pytest.approx((-0.4, 1.0, 1.4, 2.4))


def test_an_off_axis_pad_is_boxed_turned_for_a_part_and_the_key_is_the_front(tmp_path, library):
    """``pad_rect_world``: Chiral's pad 7 is drawn at 30° inside the footprint.
    Its box is the turned rectangle's, on both sides (the back entry holds the
    angle negated). A footprint KEY is the front-side footprint: on the back it
    turns the pad the wrong way, and gives a drill offset unmirrored — which is
    why ``placement_suite`` now hands it a part."""
    rows = _rows(tmp_path, library, CHIRAL)
    assert any(p.oblique for p in rows[0].pads)
    assert oracle.err_pad_rect_world_oblique(rows) <= TOL_MM
    back = [r for r in rows if r.side == "back"]
    front = [r for r in rows if r.side == "front"]
    assert oracle.err_pad_rect_world_key(front) <= TOL_MM
    # pad 11's offset is (0.3, 0.15): mirrored it is 2 x 0.15 mm away in y
    assert oracle.err_pad_rect_world_key(back) == pytest.approx(0.3, abs=TOL_MM)


# --- placement_suite: a part, not a footprint key ------------------------------------

def test_the_suites_pin_gap_reads_a_back_side_companions_offset_mirrored(tmp_path, library):
    library(BARE)
    errs = oracle.pin_gap_errors(tmp_path, BARE)
    assert errs["front"] <= TOL_MM
    assert errs["back"] <= TOL_MM


def test_a_footprint_key_gave_the_back_side_companion_the_front_side_offset(
        tmp_path, library, monkeypatch):
    """The measurement behind it: hand ``pad_rect_world`` the key again and the
    back-side gap is out by twice the offset's ``y`` (pad 3: 2 x 0.4 mm)."""
    from kicad_mcp.authoring.recipes import placement_suite as suite
    library(BARE)
    monkeypatch.setattr(suite, "_spec_parts", lambda spec: {
        str(p["ref"]): str(p.get("footprint", "")) for p in spec["parts"]})
    errs = oracle.pin_gap_errors(tmp_path, BARE)
    assert errs["front"] <= TOL_MM
    assert errs["back"] == pytest.approx(0.8, abs=1e-3)


# --- hot_loop_escape -----------------------------------------------------------------

_ESCAPE_PINS = ["11", "6", "5", "4"]         # 11 is the pad with the drill offset


def test_an_escape_clears_the_offset_pads_copper_and_leaves_it_from_its_copper(
        tmp_path, library):
    library(CHIRAL)
    got = oracle.escape_scan(tmp_path, CHIRAL, _ESCAPE_PINS)
    assert got["wires"] > 100 and got["wide_wires"] > 100
    assert got["crowded"] == [0, 0]
    assert got["sw_start_off_copper_mm"] == pytest.approx([0.0, 0.0], abs=TOL_MM)
    assert got["wide_start_off_copper_mm"] == pytest.approx([0.0, 0.0], abs=TOL_MM)


def test_without_the_offset_an_escape_runs_into_the_copper(tmp_path, library, monkeypatch):
    """The same scan with the entry's offset hidden: escapes the generator
    passes as clear are inside its own margin of pad 11's copper, and a
    wide-net escape leaving pad 11 starts 0.3 - 0.12 mm outside it. Nothing
    changes at a pad that has no offset."""
    library(CHIRAL)
    oracle.build_rows(tmp_path, CHIRAL)                  # registers the entry
    monkeypatch.delitem(FOOTPRINT_CATALOG[CHIRAL], "pad_shape_offsets")
    got = oracle.escape_scan(tmp_path, CHIRAL, _ESCAPE_PINS)
    assert got["crowded"][0] > 0 and got["crowded"][1] == 0
    assert got["wide_start_off_copper_mm"][0] == pytest.approx(0.18, abs=TOL_MM)
    assert got["wide_start_off_copper_mm"][1] <= TOL_MM
    assert got["sw_start_off_copper_mm"][0] > TOL_MM
    assert got["sw_start_off_copper_mm"][1] <= TOL_MM


# --- shown fine ----------------------------------------------------------------------

@pytest.mark.parametrize("fp_id", [CHIRAL, BARE])
def test_the_drawn_courtyard_trim_reads_no_pad_of_an_entry_with_an_offset(
        tmp_path, library, fp_id):
    """``_drawn_extent_corner_points`` trims a drawn courtyard against the
    pads' boxes at their positions — for an entry that carries
    ``courtyard_bbox``. Only ``footprint_resolver.drawn_extents`` sets that key
    and only ``library_footprint.build_catalog_entry`` sets an offset, so the
    two never meet: the trim reads no offset pad, and stays as it is."""
    _rows(tmp_path, library, fp_id)
    entry = FOOTPRINT_CATALOG[fp_id]
    assert entry.get("pad_shape_offsets")
    assert "courtyard_bbox" not in entry and "body_bbox" not in entry
    assert geom._drawn_extent_corner_points(fp_id) == []


def test_the_resolvers_entry_is_what_its_emitter_writes(tmp_path, library, monkeypatch):
    """``footprint_resolver.footprint_to_catalog_entry`` (the datasheet /
    resolver path) drops a drill offset and a trapezoid's ``rect_delta`` — and
    so does the catalog emitter that writes its entries: the file has Chiral's
    pad 11 centred on its position and pad 8 at its ``(size)``. Model and file
    agree, so the entry is left as it is; ``trapezoid_bound`` there would box
    copper the board does not have. (That the emitted land is not the library's
    is the resolver's own approximation, flagged in its warnings.)"""
    from silkroute.parts.authoring.footprint_resolver import footprint_to_catalog_entry
    from silkroute.parts.footprints.parse import parse_kicad_mod
    library(CHIRAL)
    key = "Resolver3561:Chiral"
    entry, _warnings = footprint_to_catalog_entry(
        parse_kicad_mod(FIXTURE / "lib" / "Flip3506.pretty" / "Chiral.kicad_mod"))
    assert "pad_shape_offsets" not in entry and "courtyard_bbox" in entry
    monkeypatch.setitem(FOOTPRINT_CATALOG, key, entry)

    def spec_of(_fp_id, side):
        spec = oracle.spec_for(CHIRAL, side)
        return {**spec, "parts": [{**p, "footprint": key} for p in spec["parts"]]}
    rows = oracle.build_rows(tmp_path, key, spec_of=spec_of)
    assert not any(p.moved or p.trapezoid or p.oblique for r in rows for p in r.pads)
    assert oracle.err_envelope(rows) <= TOL_MM
    assert oracle.err_outline_bbox(rows) <= TOL_MM
    assert oracle.err_outline_fit(rows)[0] <= TOL_MM
    assert oracle.err_pin_order_box(rows) <= TOL_MM


@pytest.mark.parametrize("fp_id", _stock_params())
def test_a_stock_pads_side_of_its_package_is_read_from_its_position(tmp_path, library, fp_id):
    """``placement_channels._sides``: over the stock rows the copper centres
    give every pad the side its position gives it — except pad 6 of the HLGA-6,
    a corner pad at 45° whose offset tips an exact tie. Its position keeps it
    in the right-hand column with pads 4 and 5; its copper centre would move it
    to the top. The position is the reading to keep."""
    from kicad_mcp.authoring.pcb import placement_channels as channels
    from kicad_mcp.authoring.pcb.placement_board import read_placed_board
    rows = _rows(tmp_path, library, fp_id)
    changed = oracle.channel_side_changes(rows)
    if fp_id != HLGA:
        assert changed == 0
        return
    assert changed == len(rows)
    part = read_placed_board(rows[0].pcb).parts[rows[0].part.ref]
    assert sorted(p.num for p in channels._sides(part)["right"]) == ["4", "5", "6"]


# --- the stock library -----------------------------------------------------------------

@pytest.mark.parametrize("fp_id", _stock_params())
def test_stock_offset_footprints_every_listed_reader_agrees_with_the_file(
        tmp_path, library, fp_id):
    _check_readers(_rows(tmp_path, library, fp_id))


@pytest.mark.parametrize("fp_id", [
    pytest.param(p.values[0], id=p.id, marks=p.marks) for p in _stock_params()
    if p.values[0] in ("Package_TO_SOT_THT:TO-92_HandSolder", HLGA)])
def test_stock_companions_pin_gap_on_either_side(tmp_path, library, fp_id):
    """TO-92_HandSolder: three pads, each 0.4 mm off its hole in ``y`` (0.8 mm
    out on the back with a key). The HLGA-6's pad 6 is at 45° with an offset."""
    errs = oracle.pin_gap_errors(tmp_path, fp_id)
    assert errs["front"] <= TOL_MM
    assert errs["back"] <= TOL_MM
