"""SR-2265 — the SR-2135 restub's move is held to the sheet's connectivity on its own.

On solar_charger_pd the restub's cheapest spot for a GND trio was the pin tip of J2.S1,
the one pin of ``Net-(J2-PadS1)``: the scorer priced it as the best place, KiCad joined
the net to GND, and the promotion's sheet-wide netlist guard put all 62 promotions back
with it. A refused spot now costs only that spot: the next cheapest that connects nothing
new is taken, and the promotions ship."""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET

from kicad_mcp.authoring.sch import promoted_glyph_restub as pgr
from kicad_mcp.authoring.sch.one_global_label import _moved_nets, _partition

# One GND glyph on a bare pin tip at (50.8, 50.8), LETHAL on PGFB's plain label.
_TEXT = ('\t(label "PGFB"\n\t\t(at 50.8 50.8 0)\n'
         "\t\t(effects (font (size 1.27 1.27)) (justify left))\n"
         '\t\t(uuid "L-plain")\n\t)\n'
         "\t(symbol\n"
         '\t\t(lib_id "power:GND")\n'
         "\t\t(at 50.8000 50.8000 0)\n"
         "\t\t(unit 1)\n"
         '\t\t(uuid "S-gnd")\n'
         "\t)\n")


def _x(text: str) -> float:
    return float(re.search(r'lib_id "power:GND"\)\n\t\t\(at ([-\d.]+)', text)[1])


def _lex(text: str) -> tuple:
    """Further left is cheaper; where it stands is the worst."""
    return (0, 0, 0, round(_x(text), 2))


def _score(text: str) -> list[dict]:
    hit = {"kind": "power_glyph_on_label", "tier": "LETHAL", "items": ["S-gnd", "L-plain"]}
    return [{"violations": {"LETHAL": [hit]}}] if _x(text) > 50 else [{"violations": {}}]


def test_unguarded_the_cheapest_spot_is_taken():
    text, moved = pgr.restub_glyphs_off_promoted(_TEXT, {"PGFB"}, _lex, _score)
    assert moved == ["S-gnd"]
    assert _x(text) == round(50.8 - 4 * 2.54, 4)


def test_a_spot_that_joins_a_net_gives_way_to_the_next_cheapest():
    asked = []

    def keeps(t):                       # the far spot lands on another net's pin
        asked.append(_x(t))
        return _x(t) > 41.0

    text, moved = pgr.restub_glyphs_off_promoted(_TEXT, {"PGFB"}, _lex, _score,
                                                 keeps_connectivity=keeps)
    assert moved == ["S-gnd"]
    assert _x(text) == round(50.8 - 3 * 2.54, 4)
    # Each anchor is asked about once: its other turns connect the same thing.
    assert len(asked) == len(set(asked)) == 2


def test_a_glyph_every_spot_of_which_joins_stays_put():
    asked = []

    def keeps(t):
        asked.append(_x(t))
        return False

    text, moved = pgr.restub_glyphs_off_promoted(_TEXT, {"PGFB"}, _lex, _score,
                                                 keeps_connectivity=keeps)
    assert (text, moved) == (_TEXT, [])
    assert len(asked) == pgr._GUARD_TRIES


def _netlist(*nets) -> ET.Element:
    root = ET.Element("export")
    ns = ET.SubElement(root, "nets")
    for name, pins in nets:
        n = ET.SubElement(ns, "net", name=name)
        for ref, pin in pins:
            ET.SubElement(n, "node", ref=ref, pin=pin)
    return root


def test_a_failed_guard_names_the_nets_that_moved():
    gnd = [("C1", "2"), ("J2", "A1")]
    before = _partition(_netlist(("GND", gnd), ("/Net-(J2-PadS1)", [("J2", "S1")]),
                                 ("VBUS", [("J2", "A4")])))
    after = _netlist(("Net-(J2-PadS1)", [*gnd, ("J2", "S1")]), ("VBUS", [("J2", "A4")]))
    assert _moved_nets(before, after) == [{"name": "Net-(J2-PadS1)", "pins": 3}]
