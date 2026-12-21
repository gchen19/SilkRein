"""SR-2080 — a ``*.Fab`` graphic wholly outside the drawn courtyard is not the body.

SR-2068 sized an ingested footprint by pads ∪ drawn ``*.Fab`` ∪ drawn courtyard,
and its residual read TE ``2328702-6`` as "a connector whose F.Fab draws the
mating-side overhang" (F.Fab to y = -4.16 mm, courtyard to -2.53). Measured,
that is not what the file draws: the body is a 5.00 x 3.84 mm rectangle INSIDE
the courtyard, and the -4.16 is the pin-1 marker — a 0.76 mm circle on F.Fab,
1.25 mm beyond the courtyard. Amphenol ``F3311A7H121024E200`` is the same
export style. Of the 49 ``.kicad_mod`` files in the repo these are the only
ones whose F.Fab reaches past their courtyard, and both do it with the marker.

Counting the marker made each connector 1.88 mm deeper than it is. Placed as an
edge connector on a 26 x 18 mm board the 6-way lay long axis ACROSS the top
edge, and the 24-way sat 2.36 mm inboard with the IC's pads on top of its own
(three ``shorting_items`` in KiCad DRC).

The rule: with a drawn courtyard, a ``*.Fab`` graphic that does not reach it is
an annotation. A body that CROSSES its courtyard still counts in full
(``test_body_past_the_drawn_courtyard_still_counts`` in the SR-2068 file), and a
file with no courtyard keeps every ``*.Fab`` graphic.
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from kicad_mcp.authoring import pcb_writer
from kicad_mcp.authoring.footprint_resolver import (
    drawn_extents,
    footprint_to_catalog_entry,
)
from kicad_mcp.authoring.pcb import footprint_geom as geom
from kicad_mcp.authoring.pcb.board_placer import place_board
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.footprints.parse import parse_kicad_mod
from tests import _vendor_cad
from tests.conftest import seeded_footprints

_REPO = Path(__file__).resolve().parents[2]
_TE = (_REPO / "solar_charger" / "2328702_6" / "KiCADv6" / "footprints.pretty"
       / "CONN6_2328702-6_TEC.kicad_mod")
_AMP = (_REPO / "solar_charger" / "F3311A7H121024E200" / "KiCADv6" / "footprints.pretty"
        / "CONN_F3311A7H121024E200_AMP.kicad_mod")
_DATA = Path(__file__).parent / "datasets"
_RWL = _DATA / "phase17_tps61235" / "footprints.pretty" / "RWL0009A.kicad_mod"
_KEYS = ("t2080:te", "t2080:amp", "t2080:syn")

_SYNTH = """(footprint "SYN"
  (layer "F.Cu")
  (attr smd)
  (fp_rect (start -1 -2) (end 1 2) (stroke (width 0.1) (type solid)) (layer "F.Fab"))
  {extra}
  {courtyard}
  (pad "1" smd rect (at -1.5 0) (size 1 1) (layers "F.Cu" "F.Paste" "F.Mask"))
  (pad "2" smd rect (at 1.5 0) (size 1 1) (layers "F.Cu" "F.Paste" "F.Mask"))
)
"""
_CRT = ('(fp_rect (start -3 -2.6) (end 3 2.6) (stroke (width 0.05) (type solid))'
        ' (layer "F.CrtYd"))')
_DOT = ('(fp_circle (center -1.5 -4) (end -1.1 -4) (stroke (width 0.5) (type solid))'
        ' (layer "F.Fab"))')


@pytest.fixture(autouse=True)
def _catalog_teardown():
    with seeded_footprints(*_KEYS):
        yield


def _seed(key: str, path: Path) -> SimpleNamespace:
    entry, _warns = footprint_to_catalog_entry(parse_kicad_mod(path))
    pcb_writer.FOOTPRINT_CATALOG[key] = entry
    return SimpleNamespace(ref="J1", footprint=key, rotation_deg=0.0)


def _synth_extents(tmp_path, *, extra: str = "", courtyard: str = _CRT) -> dict:
    f = tmp_path / "SYN.kicad_mod"
    f.write_text(_SYNTH.format(extra=extra, courtyard=courtyard))
    return drawn_extents(parse_kicad_mod(f))


# --- what the adapter records -------------------------------------------------


@pytest.mark.parametrize("path, body, was_north", [
    (_TE, (-2.5019, -1.9177, 2.5019, 1.9177), -4.16),
    (_AMP, (-6.9977, -1.524, 6.9977, 1.524), -3.88),
])
def test_the_pin1_marker_outside_the_courtyard_is_not_the_body(path, body, was_north):
    _vendor_cad.require(path)
    ext = drawn_extents(parse_kicad_mod(path))
    assert ext["body_bbox"] == pytest.approx(body)
    crt = ext["courtyard_bbox"]
    # the marker is beyond the courtyard, the body rectangle inside it
    assert was_north < crt[1] < ext["body_bbox"][1]


def test_a_fab_graphic_wholly_outside_the_courtyard_is_dropped(tmp_path):
    assert _synth_extents(tmp_path, extra=_DOT)["body_bbox"] == pytest.approx((-1, -2, 1, 2))


def test_a_fab_graphic_that_reaches_the_courtyard_counts(tmp_path):
    # a tab from inside the courtyard out to y = -4: plastic, crossing the line
    tab = ('(fp_line (start 0 -2) (end 0 -4) (stroke (width 0.1) (type solid))'
           ' (layer "F.Fab"))')
    assert _synth_extents(tmp_path, extra=tab)["body_bbox"] == pytest.approx((-1, -4, 1, 2))
    # ... and one that only TOUCHES the courtyard line is not "outside" either
    touch = _DOT.replace("(center -1.5 -4) (end -1.1 -4)", "(center -1.5 -3) (end -1.1 -3)")
    assert _synth_extents(tmp_path, extra=touch)["body_bbox"] == pytest.approx(
        (-1.9, -3.4, 1, 2))


def test_a_body_outline_that_encloses_the_courtyard_is_one_shape(tmp_path):
    """The generated through-hole pin header draws its courtyard 0.17 mm INSIDE
    its body, and the body as four lines — each of which, taken alone, lies
    wholly outside the courtyard. The outline is one shape and it is the body."""
    lines = "\n  ".join(
        f'(fp_line (start {a} {b}) (end {c} {d}) (stroke (width 0.1) (type solid))'
        f' (layer "F.Fab"))'
        for a, b, c, d in ((-5.08, -1.27, 5.08, -1.27), (5.08, -1.27, 5.08, 1.27),
                           (5.08, 1.27, -5.08, 1.27), (-5.08, 1.27, -5.08, -1.27)))
    crt = _CRT.replace("(start -3 -2.6) (end 3 2.6)", "(start -4.91 -1.1) (end 4.91 1.1)")
    f = tmp_path / "HDR.kicad_mod"
    f.write_text(_SYNTH.format(extra=lines, courtyard=crt).replace(
        '(fp_rect (start -1 -2) (end 1 2) (stroke (width 0.1) (type solid)) (layer "F.Fab"))',
        ""))
    ext = drawn_extents(parse_kicad_mod(f))
    assert ext["body_bbox"] == pytest.approx((-5.08, -1.27, 5.08, 1.27))
    # ... and a marker beside that line-drawn outline is still a separate shape
    f.write_text(f.read_text().replace(lines, lines + "\n  " + _DOT))
    assert drawn_extents(parse_kicad_mod(f))["body_bbox"] == pytest.approx(
        (-5.08, -1.27, 5.08, 1.27))


def test_without_a_drawn_courtyard_every_fab_graphic_counts(tmp_path):
    ext = _synth_extents(tmp_path, extra=_DOT, courtyard="")
    assert "courtyard_bbox" not in ext
    assert ext["body_bbox"] == pytest.approx((-1.9, -4.4, 1, 2))


def test_only_annotations_on_fab_leaves_no_body(tmp_path):
    f = tmp_path / "SYN.kicad_mod"
    f.write_text(_SYNTH.format(extra="", courtyard=_CRT).replace(
        "(start -1 -2) (end 1 2)", "(start -1 -9) (end 1 -8)"))
    ext = drawn_extents(parse_kicad_mod(f))
    assert set(ext) == {"courtyard_bbox"}


def test_rwl0009a_is_untouched():
    _vendor_cad.require(_RWL)
    """The SR-2068 body is the drawn F.Fab outline, the pin-1 chamfer and the
    silk dot add nothing. (#445: the generated file draws the nominal 2.5 mm
    body and a courtyard; the UltraLibrarian one drew 2.6 mm and none.)"""
    ext = drawn_extents(parse_kicad_mod(_RWL))
    assert ext == {"body_bbox": pytest.approx((-1.25, -1.25, 1.25, 1.25)),
                   "courtyard_bbox": pytest.approx((-1.77, -1.5, 1.77, 1.7))}


# --- what the placer sees -----------------------------------------------------


def test_te_envelope_is_the_drawn_courtyard_not_the_marker():
    _vendor_cad.require(_TE)
    part = _seed("t2080:te", _TE)
    crt = pcb_writer.FOOTPRINT_CATALOG["t2080:te"]["courtyard_bbox"]
    x0, y0, x1, y1 = geom.courtyard_offset_rect(part)          # default clearance
    # never past the courtyard the vendor drew (4 um of drafting-grid rounding
    # on the pad side, as on WQFN-HR18), and 1.88 mm short of the old -4.16 - 0.25
    assert (x0, y0, x1, y1) == pytest.approx(crt, abs=0.005)
    assert y1 - y0 == pytest.approx(4.70, abs=0.01)             # was 6.58


def _edge_board(key: str, pins: list[str]):
    parts = [{"ref": "J1", "value": "FFC", "footprint": key,
              "role": "edge_connector", "edge": "top"},
             {"ref": "U1", "value": "IC", "footprint": "SOIC-8"},
             {"ref": "C1", "value": "100n", "footprint": "0603"}]
    nets = [{"name": "VCC", "nodes": [["U1", "8"], ["C1", "1"]]},
            {"name": "GND", "nodes": [["U1", "7"], ["C1", "2"], ["J1", "MP"]]}]
    for i, pin in enumerate(pins, start=1):
        parts.append({"ref": f"R{i}", "value": "1k", "footprint": "0603"})
        nets.append({"name": f"S{i}", "nodes": [["J1", pin], [f"R{i}", "1"]]})
        nets.append({"name": f"T{i}", "nodes": [[f"R{i}", "2"], ["U1", str(i)]]})
    circuit = parse_spec({"parts": parts, "nets": nets, "board": {"size_mm": [26.0, 18.0]}})
    return circuit, place_board(circuit)


def _env(circuit, placement, ref):
    part = next(p for p in circuit.parts if p.ref == ref)
    x, y = placement.positions[ref]
    r = geom.courtyard_offset_rect(part, rot_deg=placement.rotations[ref], clearance_mm=0.0)
    return (x + r[0], y + r[1], x + r[2], y + r[3])


@pytest.mark.parametrize("key, path, depth", [
    ("t2080:te", _TE, 4.198), ("t2080:amp", _AMP, 3.524)])
def test_edge_connector_lies_along_its_edge_and_clear_of_the_interior(key, path, depth):
    _vendor_cad.require(path)
    _seed(key, path)
    circuit, placement = _edge_board(key, [str(i) for i in range(1, 7)])
    # long axis ALONG the top edge (the marker made the 6-way 5.0 wide x 6.1 deep,
    # so "long axis along the edge" turned it across)
    assert placement.rotations["J1"] % 180.0 == 0.0
    j = _env(circuit, placement, "J1")
    assert j[3] - j[1] == pytest.approx(depth, abs=0.005)
    assert j[1] == pytest.approx(0.75, abs=0.01)                # seated at the edge inset
    # nothing in the interior on top of it (the 24-way had U1's pads on its own)
    for p in circuit.parts:
        if p.ref != "J1":
            assert geom.rect_gap(j, _env(circuit, placement, p.ref)) > 0.0, p.ref
