"""SR-2068 — an ingested footprint is sized by what it DRAWS, not by its pads alone.

``footprint_to_catalog_entry`` adapts a fetched / datasheet-extracted
``.kicad_mod`` into a pad-only catalog entry, so the placer's envelope was the
pad union. A leadless package has no land on a side that carries no terminal:
TI ``RWL0009A`` (TPS61235P) reaches y = -0.99 mm in copper and -1.30 mm in
plastic at its maximum outline (-1.25 nominal, which the footprint generated
since #445 draws). Since SR-1901 the companion passes size a part by its real box, so the
inductor sat 0.5 mm closer to the IC than the package allows and the GND return
via beside U1.1 lost its room (the strategic-copper router test, ``2 <= 1``).

The entry now carries ``body_bbox`` (``*.Fab``) and ``courtyard_bbox``
(``*.CrtYd``) and the envelope unions them with the pads — the body as drawn,
the courtyard pulled in by the clearance every caller adds back.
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
from kicad_mcp.footprints.parse import parse_kicad_mod
from tests.conftest import seeded_footprints

_DATA = Path(__file__).parent / "datasets"
_RWL = _DATA / "phase17_tps61235" / "footprints.pretty" / "RWL0009A.kicad_mod"
_RYK = _DATA / "phase17_bq25622" / "footprints.pretty" / "WQFN-HR18__RYK_TEX.kicad_mod"
_KEYS = ("t2068:rwl", "t2068:ryk", "t2068:syn", "t2068:padonly")


@pytest.fixture(autouse=True)
def _catalog_teardown():
    with seeded_footprints(*_KEYS):
        yield


def _seed(key: str, path: Path) -> SimpleNamespace:
    entry, _warns = footprint_to_catalog_entry(parse_kicad_mod(path))
    pcb_writer.FOOTPRINT_CATALOG[key] = entry
    return SimpleNamespace(ref="U1", footprint=key, rotation_deg=0.0)


def _pad_union(key: str) -> tuple[float, float, float, float]:
    pads = pcb_writer.FOOTPRINT_CATALOG[key]["pads"]
    return (min(x - w / 2 for _n, (x, _y), (w, _h) in pads),
            min(y - h / 2 for _n, (_x, y), (_w, h) in pads),
            max(x + w / 2 for _n, (x, _y), (w, _h) in pads),
            max(y + h / 2 for _n, (_x, y), (_w, h) in pads))


_SYNTH = """(footprint "SYN"
  (layer "F.Cu")
  (attr smd)
  (fp_text user "%R" (at 0 9) (layer "F.Fab") (effects (font (size 1 1) (thickness 0.15))))
  (fp_rect (start -1 -2) (end 1 2) (stroke (width 0.4) (type solid)) (layer "F.Fab"))
  (fp_line (start -3 -2.6) (end 3 -2.6) (stroke (width 0.05) (type solid)) (layer "F.CrtYd"))
  (fp_line (start 3 -2.6) (end 3 2.6) (stroke (width 0.05) (type solid)) (layer "F.CrtYd"))
  (fp_line (start 3 2.6) (end -3 2.6) (stroke (width 0.05) (type solid)) (layer "F.CrtYd"))
  (fp_line (start -3 2.6) (end -3 -2.6) (stroke (width 0.05) (type solid)) (layer "F.CrtYd"))
  (fp_line (start -9 -9) (end 9 9) (stroke (width 0.12) (type solid)) (layer "F.SilkS"))
  (pad "1" smd rect (at -1.5 0) (size 1 1) (layers "F.Cu" "F.Paste" "F.Mask"))
  (pad "2" smd rect (at 1.5 0) (size 1 1) (layers "F.Cu" "F.Paste" "F.Mask"))
)
"""


def _synth(tmp_path, text: str = _SYNTH) -> SimpleNamespace:
    f = tmp_path / "SYN.kicad_mod"
    f.write_text(text)
    return _seed("t2068:syn", f)


# --- what the adapter records -------------------------------------------------


def test_adapter_records_the_drawn_body_of_rwl0009a():
    fp = parse_kicad_mod(_RWL)
    ext = drawn_extents(fp)
    assert ext["body_bbox"] == pytest.approx((-1.25, -1.25, 1.25, 1.25))
    # the generated file (#445) draws a courtyard: pads + body + 0.25 mm
    assert ext["courtyard_bbox"] == pytest.approx((-1.77, -1.5, 1.77, 1.7))
    entry, _ = footprint_to_catalog_entry(fp)
    assert entry["body_bbox"] == ext["body_bbox"]
    assert entry["courtyard_bbox"] == ext["courtyard_bbox"]


def test_extents_are_centrelines_and_ignore_text_and_silk(tmp_path):
    f = tmp_path / "SYN.kicad_mod"
    f.write_text(_SYNTH)
    ext = drawn_extents(parse_kicad_mod(f))
    # 0.4 mm stroke does not grow the body; the F.Fab "%R" at y=9 and the
    # 18 mm silk diagonal are not outlines of anything.
    assert ext == {"body_bbox": pytest.approx((-1.0, -2.0, 1.0, 2.0)),
                   "courtyard_bbox": pytest.approx((-3.0, -2.6, 3.0, 2.6))}


def test_pads_only_file_adds_no_keys(tmp_path):
    f = tmp_path / "P.kicad_mod"
    f.write_text('(footprint "P" (layer "F.Cu") (attr smd)\n'
                 '  (pad "1" smd rect (at -1 0) (size 1 1) (layers "F.Cu"))\n'
                 '  (pad "2" smd rect (at 1 0) (size 1 1) (layers "F.Cu")))\n')
    entry, _ = footprint_to_catalog_entry(parse_kicad_mod(f))
    assert set(entry) == {"pads", "attr", "namespace"}
    pcb_writer.FOOTPRINT_CATALOG["t2068:padonly"] = entry
    assert geom._drawn_extent_corner_points("t2068:padonly") == []


# --- what the placer sees -----------------------------------------------------


def test_rwl0009a_envelope_covers_the_body_where_no_pad_does():
    part = _seed("t2068:rwl", _RWL)
    px0, py0, px1, py1 = _pad_union("t2068:rwl")
    assert py0 == pytest.approx(-0.99, abs=0.01)        # the defect: pads stop here
    x0, y0, x1, y1 = geom.courtyard_offset_rect(part, clearance_mm=0.0)
    assert y0 == pytest.approx(-1.25)                   # the body, not the pads
    assert y1 == pytest.approx(py1)                     # pads already past the body
    assert (x0, x1) == pytest.approx((-max(-px0, px1), max(-px0, px1)))
    # ...and the default courtyard is that plus the clearance, nothing else.
    c = geom.COURTYARD_CLEARANCE_MM
    assert geom.courtyard_offset_rect(part) == pytest.approx((x0 - c, y0 - c, x1 + c, y1 + c))


def test_rwl0009a_envelope_rotates_with_the_part():
    part = _seed("t2068:rwl", _RWL)
    r0 = geom.courtyard_offset_rect(part, rot_deg=0.0, clearance_mm=0.0)
    r180 = geom.courtyard_offset_rect(part, rot_deg=180.0, clearance_mm=0.0)
    assert r180 == pytest.approx((-r0[2], -r0[3], -r0[0], -r0[1]))
    r90 = geom.courtyard_offset_rect(part, rot_deg=90.0, clearance_mm=0.0)
    assert (r90[2] - r90[0], r90[3] - r90[1]) == pytest.approx(
        (r0[3] - r0[1], r0[2] - r0[0]))
    # the body edge is on one of the four sides at 90 deg, at 1.25 mm
    assert 1.25 in [pytest.approx(abs(v)) for v in r90]


def test_a_drawn_courtyard_equal_to_pads_plus_clearance_moves_nothing():
    """WQFN-HR18 (BQ25622): F.CrtYd is pads + 0.25 + 4 um of drafting-grid
    rounding, the body is inside the pads. Counting the courtyard as drawn
    would grow the part 0.25 mm a side; counting the 4 um would move a
    grid-snap tie. The envelope is the pad union, to the bit."""
    part = _seed("t2068:ryk", _RYK)
    cat = pcb_writer.FOOTPRINT_CATALOG["t2068:ryk"]
    assert "courtyard_bbox" in cat and "body_bbox" in cat
    px0, py0, px1, py1 = _pad_union("t2068:ryk")
    hx, hy = max(-px0, px1), max(-py0, py1)
    assert geom.courtyard_offset_rect(part, clearance_mm=0.0) == pytest.approx(
        (-hx, -hy, hx, hy), abs=1e-12)


def test_a_wider_drawn_courtyard_is_the_default_envelope(tmp_path):
    """Pads reach x = ±2.0 (+0.25 = 2.25); the file draws its courtyard at
    ±3.0 x ±2.6. The default-clearance envelope is the drawn courtyard on x.
    On y the body (±2.0) + 0.25 = 2.25 is inside the drawn 2.6 as well."""
    part = _synth(tmp_path)
    assert geom.courtyard_offset_rect(part) == pytest.approx((-3.0, -2.6, 3.0, 2.6))
    hw, hh = geom.courtyard_half_extents(part)
    assert (hw, hh) == pytest.approx((3.0, 2.6))


def test_body_past_the_drawn_courtyard_still_counts(tmp_path):
    """A connector whose body overhangs its own courtyard (TE 2328702-6: F.Fab
    to y = -4.16, F.CrtYd to -2.53): the plastic is there."""
    part = _synth(tmp_path, _SYNTH.replace("(start -1 -2) (end 1 2)",
                                           "(start -1 -4) (end 1 2)"))
    _x0, y0, _x1, y1 = geom.courtyard_offset_rect(part, clearance_mm=0.0)
    assert y0 == pytest.approx(-4.0)
    assert y1 == pytest.approx(2.6 - geom.COURTYARD_CLEARANCE_MM)


def test_static_chip_family_envelope_is_untouched():
    """A static chip family is no longer pad-ONLY — since SR-2657 it carries its
    nominal body as ``body_bbox`` — but a chip body sits inside its own lands,
    so the 0603's envelope is still exactly the pad union + 0.25 mm."""
    part = SimpleNamespace(ref="C1", footprint="0603", rotation_deg=0.0)
    assert sorted(geom._envelope_corner_points(part)) == [
        (-0.8, -0.4), (-0.8, 0.4), (0.8, -0.4), (0.8, 0.4)]
    assert geom.courtyard_offset_rect(part, rot_deg=0.0) == pytest.approx(
        (-1.525, -0.75, 1.525, 0.75))
