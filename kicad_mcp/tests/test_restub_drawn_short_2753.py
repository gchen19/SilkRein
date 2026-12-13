"""SR-2753 — the SR-2135 restub never buys its way off a label with a drawn short.

On solar_charger_full sheet_p1 a GND trio stood LETHAL on J2's promoted SHIELD flag. The
restub's cheapest spot, on J2.S1's pin tip, was refused by KiCad (SR-2265: it joins the
nets). The next cheapest was one pitch further: the new stub ran straight THROUGH the
tip. KiCad joins nothing there (no wire end, no junction), so the guard passed it, and
three ``power_glyph_on_label`` became one ``wire_through_foreign_pin`` plus one
``label_anchor_on_foreign_wire`` — a cheaper lex and a sheet that reads as SHIELD tied
to GND. A spot that ADDS a LETHAL of either kind is now skipped for the next one.
"""
from __future__ import annotations

import re

from kicad_mcp.authoring.sch import promoted_glyph_restub as pgr

_PITCH = 2.54
# One GND glyph on a bare pin tip at (50.8, 50.8), LETHAL on the promoted flag "SHIELD".
# A foreign pin tip stands 3 pitches to its left, at (43.18, 50.8).
_TEXT = ('\t(global_label "SHIELD"\n\t\t(shape bidirectional)\n\t\t(at 43.18 50.8 0)\n'
         "\t\t(effects (font (size 1.27 1.27)) (justify left))\n"
         '\t\t(uuid "L-flag")\n\t)\n'
         "\t(symbol\n"
         '\t\t(lib_id "power:GND")\n'
         "\t\t(at 50.8000 50.8000 0)\n"
         "\t\t(unit 1)\n"
         '\t\t(uuid "S-gnd")\n'
         "\t)\n")
_PIN_X = round(50.8 - 3 * _PITCH, 4)


def _at(text: str) -> tuple[float, float]:
    m = re.search(r'lib_id "power:GND"\)\n\t\t\(at ([-\d.]+) ([-\d.]+)', text)
    return float(m[1]), float(m[2])


def _lex(text: str) -> tuple:
    """Further left along the row is cheaper; off the row costs a HARD."""
    x, y = _at(text)
    return (0, int(abs(y - 50.8) > 0.01), 0, round(x, 2))


def _findings(text: str, *, standing: int = 0) -> list[dict]:
    """The glyph is on the flag until it clears it leftwards; a stub that reaches PAST
    the foreign pin tip is drawn through it and under the flag anchored there."""
    x, y = _at(text)
    lethal = [{"kind": "wire_through_foreign_pin", "tier": "LETHAL", "items": [f"old-{i}"]}
              for i in range(standing)]
    on_row = abs(y - 50.8) < 0.01
    if not on_row or x > _PIN_X + 0.01:
        if on_row and x > 50.0:
            lethal.append({"kind": "power_glyph_on_label", "tier": "LETHAL",
                           "items": ["S-gnd", "L-flag"]})
    elif x < _PIN_X - 0.01:
        lethal += [{"kind": "wire_through_foreign_pin", "tier": "LETHAL", "items": ["W"]},
                   {"kind": "label_anchor_on_foreign_wire", "tier": "LETHAL",
                    "items": ["L-flag", "W"]}]
    return [{"violations": {"lethal": lethal}}]


def test_the_scorer_stub_reports_what_the_real_one_did():
    """Sanity on the stand-in: 4 pitches left is the cheapest lex AND the drawn short."""
    far = _TEXT.replace("(at 50.8000 50.8000 0)", f"(at {50.8 - 4 * _PITCH:.4f} 50.8000 0)")
    assert _lex(far) < _lex(_TEXT)
    assert pgr._drawn_shorts(_findings(far)) == 2
    assert pgr._drawn_shorts(_findings(_TEXT)) == 0


def test_a_spot_whose_stub_runs_through_a_foreign_pin_is_not_taken():
    text, moved = pgr.restub_glyphs_off_promoted(_TEXT, {"SHIELD"}, _lex, _findings)
    assert moved == ["S-gnd"]
    assert _at(text) == (_PIN_X, 50.8)           # the next cheapest: 3 pitches, not 4
    assert pgr._drawn_shorts(_findings(text)) == 0


def test_with_kicad_refusing_the_pin_tip_the_glyph_stops_short_of_it():
    """The solar_charger_full sequence: the tip joins (KiCad says no), the spot past it
    draws the short (the scorer says no) — the glyph takes the spot before both."""
    asked = []

    def keeps(t):
        asked.append(_at(t)[0])
        return abs(_at(t)[0] - _PIN_X) > 0.01

    text, moved = pgr.restub_glyphs_off_promoted(_TEXT, {"SHIELD"}, _lex, _findings,
                                                 keeps_connectivity=keeps)
    assert moved == ["S-gnd"]
    assert _at(text) == (round(50.8 - 2 * _PITCH, 4), 50.8)
    assert round(50.8 - 4 * _PITCH, 4) not in asked   # never offered to KiCad at all


def test_a_drawn_short_the_sheet_already_carries_does_not_block_a_move():
    """The rule is "adds none", not "has none": an unrelated standing finding elsewhere
    on the sheet leaves every clean spot on offer."""
    def score(t):
        return _findings(t, standing=1)

    text, moved = pgr.restub_glyphs_off_promoted(_TEXT, {"SHIELD"}, _lex, score)
    assert moved == ["S-gnd"]
    assert _at(text) == (_PIN_X, 50.8)


def test_both_lenses_count():
    one = {"violations": {"lethal": [
        {"kind": "wire_through_foreign_pin", "tier": "LETHAL", "items": ["a"]},
        {"kind": "wire_through_foreign_pin", "tier": "HARD", "items": ["b"]},
        {"kind": "power_glyph_on_label", "tier": "LETHAL", "items": ["c"]}]}}
    assert pgr._drawn_shorts([one, one]) == 2
    assert pgr._drawn_shorts([{"violations": {}}]) == 0
