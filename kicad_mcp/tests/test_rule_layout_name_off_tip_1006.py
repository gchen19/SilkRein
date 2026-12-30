"""#1006: a 17-part sheet is drawn by the drafting rules under ``auto``, and no net name stands
right at the tip of another net's ground or supply symbol.

The text of ``TIMING`` stood 0.5 mm under a ground symbol. Nothing touched, but the two read as one,
and ``score_schematic``, whose boxes are larger than the ink, called it LETHAL
``power_glyph_on_label``. The same wire had free room on both sides.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from silkrein.authoring.authoring.emit_scans import _scan_lethal_other
from silkrein.authoring.authoring.project_builder import build_project
from silkrein.parts.authoring.stock_symbols import stock_index
from silkrein.schematic.authoring.rule_layout.grid import boxes_overlap
from silkrein.schematic.authoring.rule_layout.net_names import name_wire
from silkrein.schematic.authoring.rule_layout.sheet import Drawing
from silkrein.schematic.authoring.sch_gd.verification.netlist import KICAD_CLI

from tests._circuits_366 import written

SPEC = Path(__file__).parent / "data/sheet_layout_1006/timer_amp.json"
STEP = 1.27
pytestmark = pytest.mark.skipif("Device:R" not in stock_index(),
                                reason="KiCad's symbol libraries are not installed")


def _wire(cells: int, tip_at: float | None, turn: int = 0, net: str = "GND") -> Drawing:
    """A level wire of ``SIG`` and, above it, a symbol whose tip ends 0.5 mm over its name."""
    d = Drawing(written("R1 | 10k", f"SIG: R1.1\n{net}: R1.2"))
    d.place("R1", (10 * STEP, 10 * STEP), 0)
    d.wire("SIG", (40 * STEP, 40 * STEP), ((40 + cells) * STEP, 40 * STEP))
    if tip_at is not None:
        d.power(net, (tip_at * STEP, 36 * STEP), turn)
    return d


def _name_and_glyph(d: Drawing):
    (label,), (glyph,) = d.labels, d.powers
    return d.label_box(*label), d.glyph_boxes(*glyph)[0]


def test_the_name_goes_beside_the_symbol_and_not_under_its_tip():
    free = _wire(20, None)
    assert name_wire(free, "SIG")
    middle = free.labels[0][1]
    d = _wire(20, middle[0] / STEP + 1)
    assert name_wire(d, "SIG")
    text, glyph = _name_and_glyph(d)
    assert d.labels[0][1] != middle
    assert not boxes_overlap(text, (glyph[0], glyph[1], glyph[2], glyph[3] + STEP))


def test_a_name_with_no_other_place_stays_under_the_tip():
    """A name that stands close is still better than none."""
    d = _wire(3, 41.5)
    assert name_wire(d, "SIG")
    text, glyph = _name_and_glyph(d)
    assert glyph[3] < text[1] < glyph[3] + STEP


def test_a_symbol_that_points_away_moves_no_name():
    """The same place in front of the foot of a supply arrow, which points up."""
    free = _wire(20, None)
    assert name_wire(free, "SIG")
    d = _wire(20, free.labels[0][1][0] / STEP + 1, net="+5V")
    d.powers = [("+5V", (d.powers[0][1][0], 37.5 * STEP), 0)]
    assert name_wire(d, "SIG")
    assert d.labels == free.labels


@pytest.mark.skipif(not Path(KICAD_CLI).exists(), reason="kicad-cli is not installed")
def test_the_timer_and_amplifier_sheet_is_drawn_by_rule(tmp_path):
    r = build_project(json.loads(SPEC.read_text()), tmp_path, project_name="p", place_board=True)
    assert (r["sheet_layout"]["asked"], r["sheet_layout"]["drawn_by"]) == ("auto", "rule")
    assert r["sheet_layout"]["rules_missed"] == []
    assert _scan_lethal_other(tmp_path)["by_kind"] == {}
    assert {k: r[k]["total"] for k in ("lethal_net_merge", "lethal_visual_short",
                                       "lethal_wire_on_body", "lethal_other")} == {
        "lethal_net_merge": 0, "lethal_visual_short": 0, "lethal_wire_on_body": 0,
        "lethal_other": 0}
