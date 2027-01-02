"""#318: a power glyph drawn back along its own pin, as two paid ``usb_hs_si`` runs
shipped it (#210).

Two causes, one test block each.

**The emitter.** On the FT232H's bottom GND bank, ``_relocate_pierced_glyphs`` found
the net's coincident PWR_FLAG pierced by a wire. It handed the flag to another GND
glyph whose spot was wire-clear: one sitting on U1's own pin tip. A rot-0 flag grows
up, so it was drawn straight back up that ground pin.
``serialize_glyphs.FLAG_CARRIER_OFF_OWN_PIN`` (SR-2800) refuses such a carrier. It
shipped OFF until #318. ``power_glyph_into_own_pin`` is reporter-only (SR-2059), so
selection and the rescue never saw what it cost.

The fixture is the agent's own spec (Opus t1's ``build_project`` call), cut to the
seven parts that still reproduce: U1, its crystal, REF resistor and VCORE / VCCA
decouplers. It is built with the recorded combo of the full 11-part cut
(``connection_aware_orient``, ``power_glyph_avoid_pierce``,
``label_outward_justify``) through the golden harness's ship path.

**The scorer.** The other hit on t1 was a ``+3V3`` across C5's left pin, turned
sideways. The rule does not report a sideways glyph, but its box reaches the same
2.159 mm both ways along the pin, and float noise made one side the larger.
"""
from __future__ import annotations

import itertools
import json
import re
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch.glyph_into_own_pin import detect_glyphs_into_own_pin
from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch
from kicad_mcp.authoring.sch_gd import glue, serialize_glyphs
from kicad_mcp.authoring.sch_gd.verification import emit_cache, golden
from tests.test_glyph_into_own_pin_2059 import _SHEET

_SPEC = Path(__file__).parent / "fixtures" / "usb_hs_si_318" / "ft232h_core.json"
_COMBO = {"connection_aware_orient": True, "power_glyph_avoid_pierce": True,
          "label_outward_justify": True}


def _into_pin(tmp_path: Path, *, flags_own_place: bool = True) -> list[str]:
    spec = json.loads(_SPEC.read_text())
    saved = dict(emit_cache._RUN_CACHE)   # a monkeypatched build must not be memoized
    try:
        built = golden.shipped_build(spec, glue._run_once(spec, **_COMBO), _COMBO)
        text = golden._serialize(built, flags_own_place=flags_own_place)
    finally:
        emit_cache._RUN_CACHE.clear()
        emit_cache._RUN_CACHE.update(saved)
    n = itertools.count()
    sch = tmp_path / "usb_hs.kicad_sch"
    sch.write_text(re.sub("<UUID>", lambda _m: f"00000000-0000-4000-8000-{next(n):012d}",
                          text))
    return [v.description for v in detect_glyphs_into_own_pin(build_pool_from_sch(sch))]


def test_the_rule_is_on_by_default():
    assert serialize_glyphs.FLAG_CARRIER_OFF_OWN_PIN is True


def test_usb_hs_si_parks_no_flag_up_a_ground_pin(tmp_path):
    assert _into_pin(tmp_path) == []


@pytest.mark.slow
def test_the_rule_alone_keeps_the_flag_off_the_pin(tmp_path):
    """Since #915 a flag handed to another glyph is moved to a place of its own, which
    clears this sheet too. Without that, the rule still does (~50 s)."""
    assert _into_pin(tmp_path, flags_own_place=False) == []


@pytest.mark.slow
def test_with_the_rule_off_the_flag_goes_up_the_pin(tmp_path, monkeypatch):
    """The control of the test above: the fixture still reproduces what shipped (~50 s)."""
    monkeypatch.setattr(serialize_glyphs, "FLAG_CARRIER_OFF_OWN_PIN", False)
    hits = _into_pin(tmp_path, flags_own_place=False)
    assert len(hits) == 1 and "'GND' (power:PWR_FLAG)" in hits[0] and "rot 0" in hits[0], hits


# --- the scorer: a sideways glyph on a float tie ------------------------------

_P33 = '''    (symbol "power:+3V3" (power) (pin_names (offset 0))
      (property "Reference" "#PWR" (at 0 -3.81 0) (effects (font (size 1.27 1.27)) (hide yes)))
      (property "Value" "+3V3" (at 0 3.556 0) (effects (font (size 1.27 1.27))))
      (symbol "+3V3_0_1"
        (polyline (pts (xy -0.762 1.27) (xy 0 2.54)) (stroke (width 0) (type default))
          (fill (type none)))
        (polyline (pts (xy 0 0) (xy 0 2.54)) (stroke (width 0) (type default))
          (fill (type none)))
        (polyline (pts (xy 0 2.54) (xy 0.762 1.27)) (stroke (width 0) (type default))
          (fill (type none))))
      (symbol "+3V3_1_1" (pin power_in line (at 0 0 90) (length 0) (hide yes)
        (name "+3V3" (effects (font (size 1.27 1.27))))
        (number "1" (effects (font (size 1.27 1.27))))))))
'''


def _sideways_sheet(tmp_path: Path, rail_rot: int) -> Path:
    """t1's coordinates: a two-pin part at (259.08, 53.34) rot 90, so its left pin tip
    is 259.08 - 3.81 = 255.26999999999998, and a +3V3 at (255.27, 53.34)."""
    lead = ('        (number "1" (effects (font (size 1.27 1.27))))))))\n'
            '  (symbol (lib_id "Device:R")')
    assert lead in _SHEET
    s = _SHEET.replace(lead, lead.replace("))))))))\n", ")))))))\n" + _P33, 1), 1)
    s = s.replace('(symbol (lib_id "Device:R") (at 100 100 0)',
                  '(symbol (lib_id "Device:R") (at 259.08 53.34 90)')
    s = s.replace('(symbol (lib_id "power:GND") (at 100 103.81 ROT)',
                  f'(symbol (lib_id "power:+3V3") (at 255.27 53.34 {rail_rot})')
    s = s.replace('(property "Value" "GND" (at 100 107.62 0)',
                  '(property "Value" "+3V3" (at 255.27 49.784 0)')
    sch = tmp_path / f"c5_{rail_rot}.kicad_sch"
    sch.write_text(s)
    return sch


def test_a_sideways_rail_glyph_on_a_float_tie_is_not_reported(tmp_path):
    assert detect_glyphs_into_own_pin(build_pool_from_sch(_sideways_sheet(tmp_path, 0))) == []


def test_the_tie_tolerance_is_what_clears_it(tmp_path, monkeypatch):
    import silkrein.schematic.authoring.sch.glyph_into_own_pin as gip
    monkeypatch.setattr(gip, "_TIE_TOL_MM", 0.0)
    assert len(gip.detect_glyphs_into_own_pin(
        build_pool_from_sch(_sideways_sheet(tmp_path, 0)))) == 1


def test_a_rail_glyph_turned_into_the_pin_is_still_reported(tmp_path):
    """Rot 270 points the +3V3 arrow along +X, back along the pin (outward -X)."""
    hits = detect_glyphs_into_own_pin(build_pool_from_sch(_sideways_sheet(tmp_path, 270)))
    assert len(hits) == 1
