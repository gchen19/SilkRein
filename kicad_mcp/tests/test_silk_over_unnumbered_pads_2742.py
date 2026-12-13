"""SR-2742 — ``find_silk_over_pads`` sees every pad silk must stay off.

Before the fix the check took only NUMBERED copper pads, so silk drawn on a
mount tab, a shield tab or an NPTH peg hole was never reported. The fab clips
silk at those openings (and drills it away over a hole), which can remove a
pin-1 mark without anyone noticing: before SR-2741 the KLC silk triangle (SR-2658)
sat on ``ffc_fpc``'s left mount tab and touched a ``usb_c_receptacle_usb3_24p``
peg hole, and ``test_klc_marks_2658`` passed anyway.

What is asserted:

* an unnumbered copper pad under silk is reported as ``"<unnumbered@x,y>"``;
* an NPTH hole under silk is reported as ``"<npth@x,y>"`` — by
  ``find_silk_over_pads`` (``include_holes`` default) and by the sibling
  ``find_silk_over_holes``, which takes a per-side ``clearance_mm``;
* ``validate_footprint`` / the generate_part compliance verdict carry them as
  ``silk_over_pad`` and ``silk_over_hole``;
* pad rotation is honoured (a turned oblong tab);
* the two connector generators SR-2741 fixes are clean, and a stock KiCad
  footprint whose silk really crosses a peg hole is caught.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.connectors import generators as C
from kicad_mcp.extraction.generate_part import build_footprint_compliance
from kicad_mcp.footprints import save_to_pretty, validate_footprint
from kicad_mcp.footprints.parse import parse_kicad_mod
from kicad_mcp.footprints.validate import (
    find_silk_over_holes,
    find_silk_over_pads,
)

_PINS = (
    '  (pad "1" smd rect (at -1 0) (size 0.6 0.6) (layers "F.Cu" "F.Mask"))\n'
    '  (pad "2" smd rect (at 1 0) (size 0.6 0.6) (layers "F.Cu" "F.Mask"))\n'
)
# A filled silk triangle (the KLC pin-1 mark shape) centred on (3, 2).
_TRIANGLE = (
    '  (fp_poly (pts (xy 2.8 1.8) (xy 3.2 1.8) (xy 3 2.2)) '
    '(stroke (width 0.12)) (fill solid) (layer "F.SilkS"))\n'
)


def _write(tmp_path: Path, body: str, name: str = "fp") -> Path:
    path = tmp_path / f"{name}.kicad_mod"
    path.write_text(
        f'(footprint "{name}"\n  (version 20241229)\n  (generator t2742)\n'
        f'  (layer "F.Cu")\n{_PINS}{body})\n'
    )
    return path


def _fp(tmp_path: Path, body: str):
    return parse_kicad_mod(_write(tmp_path, body))


def test_unnumbered_mount_tab_under_silk_is_named(tmp_path):
    fp = _fp(tmp_path, '  (pad "" smd rect (at 3 2) (size 1.2 1.6) '
                       '(layers "F.Cu" "F.Mask"))\n' + _TRIANGLE)
    assert find_silk_over_pads(fp) == [("<unnumbered@3,2>", "F.SilkS")]


def test_unnumbered_tab_clear_of_silk_is_not_reported(tmp_path):
    fp = _fp(tmp_path, '  (pad "" smd rect (at 6 2) (size 1.2 1.6) '
                       '(layers "F.Cu" "F.Mask"))\n' + _TRIANGLE)
    assert find_silk_over_pads(fp) == []


def test_npth_hole_under_silk_is_named(tmp_path):
    fp = _fp(tmp_path, '  (pad "" np_thru_hole circle (at 3 2) (size 0.8 0.8) '
                       '(drill 0.8) (layers "*.Cu" "*.Mask"))\n' + _TRIANGLE)
    hit = [("<npth@3,2>", "F.SilkS")]
    assert find_silk_over_pads(fp) == hit
    assert find_silk_over_holes(fp) == hit
    assert find_silk_over_pads(fp, include_holes=False) == []


def test_hole_clearance_grows_the_hole(tmp_path):
    # Hole edge at x = 3.85; the triangle starts at x = 4.0 → 0.15 mm gap.
    fp = _fp(tmp_path, '  (pad "" np_thru_hole circle (at 3.45 2) (size 0.8 0.8) '
                       '(drill 0.8) (layers "*.Cu" "*.Mask"))\n'
                       '  (fp_poly (pts (xy 4 1.8) (xy 4.4 1.8) (xy 4.2 2.2)) '
                       '(stroke (width 0.12)) (fill solid) (layer "F.SilkS"))\n')
    assert find_silk_over_holes(fp) == []
    assert find_silk_over_holes(fp, clearance_mm=0.2) == [
        ("<npth@3.45,2>", "F.SilkS")]


def test_drill_larger_than_pad_outline_counts(tmp_path):
    """A hole whose ``(size)`` was left smaller than its drill is still the
    drill's diameter on the board."""
    fp = _fp(tmp_path, '  (pad "" np_thru_hole circle (at 2.2 2) (size 0.1 0.1) '
                       '(drill 1.4) (layers "*.Cu" "*.Mask"))\n' + _TRIANGLE)
    assert find_silk_over_holes(fp) == [("<npth@2.2,2>", "F.SilkS")]


def test_rotated_tab_uses_its_turned_outline(tmp_path):
    """A 0.4 x 3 mm tab at (3, 0): unrotated it reaches y = 1.5 and misses the
    triangle (y 1.8..2.2); turned 90° it is 3 mm wide and 0.4 tall — still
    missing. Turned 0° but placed at (3, 0.6) it reaches y = 2.1 and hits; the
    same tab turned 90° there reaches only y = 0.8 and must NOT hit."""
    tab = ('  (pad "" smd rect (at 3 0.6 {rot}) (size 0.4 3) '
           '(layers "F.Cu" "F.Mask"))\n')
    assert find_silk_over_pads(_fp(tmp_path, tab.format(rot=0) + _TRIANGLE)) == [
        ("<unnumbered@3,0.6>", "F.SilkS")]
    assert find_silk_over_pads(_fp(tmp_path, tab.format(rot=90) + _TRIANGLE)) == []


def test_numbered_pad_key_is_unchanged(tmp_path):
    fp = _fp(tmp_path, '  (fp_poly (pts (xy -1.2 -0.2) (xy -0.8 -0.2) (xy -1 0.2)) '
                       '(stroke (width 0.12)) (fill solid) (layer "F.SilkS"))\n')
    assert find_silk_over_pads(fp) == [("1", "F.SilkS")]


def test_validator_and_compliance_carry_both_kinds(tmp_path):
    body = ('  (pad "" smd rect (at 3 2) (size 1.2 1.6) (layers "F.Cu" "F.Mask"))\n'
            '  (pad "" np_thru_hole circle (at 3 2) (size 0.8 0.8) (drill 0.8) '
            '(layers "*.Cu" "*.Mask"))\n' + _TRIANGLE
            + '  (fp_rect (start -2 -1.5) (end 4 3) (stroke (width 0.05)) '
              '(layer "F.CrtYd"))\n')
    path = _write(tmp_path, body)
    rep = validate_footprint(path, include_graphics_checks=True)
    got = {(i.kind, i.pad_a) for i in rep.issues
           if i.kind in ("silk_over_pad", "silk_over_hole")}
    assert got == {("silk_over_pad", "<unnumbered@3,2>"),
                   ("silk_over_hole", "<npth@3,2>")}
    checks = {c["check"] for c in
              build_footprint_compliance(path, include_drc=False)["checks"]}
    assert {"silk_over_pad", "silk_over_hole"} <= checks


# --- the generators SR-2741 fixes ------------------------------------------
# On main before SR-2741 the KLC triangle sits on ffc_fpc's left mount tab and on
# a usb_c 24P peg hole; these were invisible to the old check.

GENERATORS = {
    "ffc_10_0p5": lambda: C.ffc_fpc(name="ffc_10_0p5", pincount=10, pitch_mm=0.5),
    "ffc_24_0p5": lambda: C.ffc_fpc(name="ffc_24_0p5", pincount=24, pitch_mm=0.5),
    "ffc_2_1p0": lambda: C.ffc_fpc(name="ffc_2_1p0", pincount=2, pitch_mm=1.0),
    "usbc16": lambda: C.usb_c_receptacle_usb2_16p(name="usbc16"),
    "usbc24": lambda: C.usb_c_receptacle_usb3_24p(name="usbc24"),
    "jst_sh_4": lambda: C.jst(name="jst_sh_4", series="SH", pincount=4),
}


@pytest.mark.parametrize("name", sorted(GENERATORS))
def test_connector_silk_clears_tabs_and_holes(tmp_path, name):
    path = save_to_pretty(GENERATORS[name](), tmp_path / "g.pretty", name)
    assert find_silk_over_pads(parse_kicad_mod(path)) == [], name
    rep = validate_footprint(path, include_graphics_checks=True)
    assert not [i for i in rep.issues
                if i.kind in ("silk_over_pad", "silk_over_hole")], name


# --- a real stock footprint ----------------------------------------------

def _stock_footprint(rel: str) -> Path | None:
    from kicad_mcp.footprints.kicad_builtin import _footprint_roots, _symbol_roots
    for root in _footprint_roots(_symbol_roots()):
        if (root / rel).is_file():
            return root / rel
    return None


_JST_XA = _stock_footprint(
    "Connector_JST.pretty/JST_XA_S02B-XASK-1_1x02_P2.50mm_Horizontal.kicad_mod")


@pytest.mark.skipif(_JST_XA is None, reason="KiCad 10 stock library absent")
def test_stock_footprint_with_silk_across_a_peg_hole_is_caught():
    """KiCad's own JST XA horizontal draws a silk stroke 0.16 mm into its
    NPTH peg hole (census SR-2742); the old check could not see it."""
    fp = parse_kicad_mod(_JST_XA)
    assert [h for h, _l in find_silk_over_holes(fp)], "peg-hole silk not seen"
