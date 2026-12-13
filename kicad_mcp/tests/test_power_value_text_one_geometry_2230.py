"""SR-2230 — a power symbol's Value text is drawn where every placer and the scorer model it.

``emit_power_symbol`` anchored the net name 3 mm along the PIN's ``outward`` vector;
``bboxes_for_power_symbol_rotations`` (the box the glue power placer, the serializer's
glyph movers, the annotation placer and both scorer lenses all reserve for the glyph)
grows the text past the arrow tip along the GLYPH's extent for the emitted rotation.
The two coincide only when the rotation was picked to match the pin — so a lateral pin
kept at rot 0, or a glyph a later pass re-rotated, drew its name beside the arrow's base
on the anchor row, inside nobody's box. 43 of the 149 visible rail names across the
101 ``sch_gd_emit`` goldens were drawn there; the GND triangle on ``+5V`` (SR-2046), the
``+5V`` over ``C9`` (SR-2052) and ``MCP1700`` on its own ``+5V`` (SR-2036 item 2) are that
text, unscored because unmodelled.

Three things are pinned here: the emitter anchors the text along the glyph's extent
whatever ``outward`` says; the scorer boxes a file whose text is elsewhere (an older
file, a hand edit) by the ink that is drawn; and the sch_gd occupancy's extent table is
the geometry module's, not a copy.
"""
from __future__ import annotations

import re

import pytest

from kicad_mcp.authoring.sch import obstacle_pool_parser_register as parser_register
from kicad_mcp.authoring.sch.label_geometry import (
    _GND_EXTENT_UNIT,
    _RAIL_EXTENT_UNIT,
    POWER_VALUE_OFFSET_MM,
    bboxes_for_power_symbol_rotations,
    power_glyph_extent_unit,
    power_value_text_anchor,
)
from kicad_mcp.authoring.sch.obstacle_pool import Kind
from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch
from kicad_mcp.authoring.sch.power_symbols import emit_power_symbol
from kicad_mcp.authoring.sch_gd import occupancy

_VALUE_AT = re.compile(r'\(property "Value" "[^"]*"\n\t\t\t\(at ([-\d.]+) ([-\d.]+) [-\d.]+\)')
_ANCHOR = (100.0, 100.0)
_OUTWARDS = ((0.0, -1.0), (1.0, 0.0), (0.0, 1.0), (-1.0, 0.0))
_RAILS = (("+5V", "power:+5V"), ("VCC", "power:VCC"), ("+3V3", "power:+3V3"),
          ("-12V", "power:-12V"))


def _value_at(block: str) -> tuple[float, float]:
    m = _VALUE_AT.search(block)
    assert m, block
    return float(m.group(1)), float(m.group(2))


def _inside(pt, bb, tol=0.0) -> bool:
    return bb[0] - tol <= pt[0] <= bb[2] + tol and bb[1] - tol <= pt[1] <= bb[3] + tol


@pytest.mark.parametrize("net,lib", _RAILS)
@pytest.mark.parametrize("rot", (0, 90, 180, 270))
@pytest.mark.parametrize("outward", _OUTWARDS)
def test_emitted_value_anchor_lies_inside_the_modelled_box(net, lib, rot, outward):
    """Whatever the pin's outward, the text anchor is inside the box the placers and
    the scorer reserve at the emitted rotation — the lateral-pin / re-rotated cases
    included (before SR-2230 those failed for every outward that is not the extent)."""
    block = emit_power_symbol(lib, net, _ANCHOR, rot, "u", "s", "seed", outward=outward)
    box = bboxes_for_power_symbol_rotations(net, _ANCHOR, lib_id=lib)[rot]
    assert _inside(_value_at(block), box), (net, rot, outward, _value_at(block), box)


@pytest.mark.parametrize("net,lib", _RAILS)
@pytest.mark.parametrize("rot", (0, 90, 180, 270))
def test_value_anchor_is_on_the_extent_axis_past_the_tip(net, lib, rot):
    ex, ey = power_glyph_extent_unit(net, rot, lib_id=lib)
    want = (_ANCHOR[0] + ex * POWER_VALUE_OFFSET_MM, _ANCHOR[1] + ey * POWER_VALUE_OFFSET_MM)
    assert power_value_text_anchor(net, _ANCHOR, rot, lib_id=lib) == pytest.approx(want)
    # The helper's direction and the bbox table's growth direction agree: the box's
    # far edge from the anchor is on the +extent side.
    bb = bboxes_for_power_symbol_rotations(net, _ANCHOR, lib_id=lib)[rot]
    centre = ((bb[0] + bb[2]) / 2 - _ANCHOR[0], (bb[1] + bb[3]) / 2 - _ANCHOR[1])
    assert centre[0] * ex + centre[1] * ey > 0, (net, rot, bb, (ex, ey))


def test_the_aligned_case_is_byte_identical():
    """A rail pin facing up at rot 0 (the common case): the outward and the extent
    coincide, so the text sits straight above the arrow, ``POWER_VALUE_OFFSET_MM``
    up (3.0 at SR-2230, 3.556 since SR-2310)."""
    block = emit_power_symbol("power:+5V", "+5V", _ANCHOR, 0, "u", "s", "seed",
                              outward=(0.0, -1.0))
    assert _value_at(block) == pytest.approx((100.0, 100.0 - POWER_VALUE_OFFSET_MM))


def test_lateral_pin_text_leaves_the_anchor_row():
    """The defect: a rail glyph on a left-facing pin kept at rot 0 drew ``+5V`` 3 mm
    LEFT of the anchor, on the anchor row (the stub's row). Now it is above the arrow."""
    block = emit_power_symbol("power:+5V", "+5V", _ANCHOR, 0, "u", "s", "seed",
                              outward=(-1.0, 0.0))
    assert _value_at(block) == pytest.approx((100.0, 100.0 - POWER_VALUE_OFFSET_MM))


def test_occupancy_extent_tables_are_the_geometry_modules():
    assert occupancy._RAIL_EXTENT is _RAIL_EXTENT_UNIT
    assert occupancy._GND_EXTENT is _GND_EXTENT_UNIT
    for rot in (0, 90, 180, 270):
        assert occupancy.glyph_extent_table("+5V")[rot] == power_glyph_extent_unit(
            "+5V", rot, lib_id="power:+5V")
        assert occupancy.glyph_extent_table("GND")[rot] == power_glyph_extent_unit(
            "GND", rot, lib_id="power:GND")


def _sheet(tmp_path, block: str):
    sch = tmp_path / "s.kicad_sch"
    sch.write_text("(kicad_sch (version 20250114) (generator \"t\")\n" + block + "\n)\n")
    return sch


def _power_obstacle(sch):
    pool = build_pool_from_sch(sch)
    obs = list(pool.iter_kind(Kind.POWER_SYMBOL))
    assert len(obs) == 1, obs
    return obs[0]


def _displaced_block():
    """``+5V`` with its Value moved beside the arrow, the way files from before
    SR-2230 (and 48/121 hand-reference rail names) carry it."""
    block = emit_power_symbol("power:+5V", "+5V", _ANCHOR, 0, "u", "s", "seed")
    moved = _VALUE_AT.sub(
        lambda m: m.group(0).replace(f"(at {m.group(1)} {m.group(2)}",
                                     f"(at {_ANCHOR[0] - 3.0:.4f} {_ANCHOR[1]:.4f}"),
        block, count=1)
    assert _value_at(moved) == (97.0, 100.0)
    return moved


def test_the_drawn_value_lever_ships_off():
    """The lever re-baselines the hand-reference frame (13 _HAND_GOLD tuples,
    the SR-1639 and calibration ledgers); it is a decision, not a default."""
    assert parser_register.SCORE_DRAWN_POWER_VALUE is False


def test_scorer_box_ignores_a_displaced_value_while_the_lever_is_off(tmp_path):
    """Off (shipped): a displaced Value leaves the box exactly the model's, so
    every frozen hand-reference lex is unchanged by this PR."""
    bb = _power_obstacle(_sheet(tmp_path, _displaced_block())).bbox
    assert bb == pytest.approx(bboxes_for_power_symbol_rotations(
        "+5V", _ANCHOR, lib_id="power:+5V")[0])


def test_scorer_boxes_a_displaced_value_by_its_drawn_ink(tmp_path, monkeypatch):
    """On: the scorer's power-symbol box covers the text where it IS."""
    monkeypatch.setattr(parser_register, "SCORE_DRAWN_POWER_VALUE", True)
    bb = _power_obstacle(_sheet(tmp_path, _displaced_block())).bbox
    text_half_w = len("+5V") * 1.27 * 0.85 / 2
    assert bb[0] <= 97.0 - text_half_w + 0.2 and bb[1] <= 100.0 - 0.6, bb
    assert bb[3] >= 100.0 + 0.6, bb


def test_scorer_box_is_unchanged_when_the_text_is_where_the_model_says(tmp_path):
    block = emit_power_symbol("power:+5V", "+5V", _ANCHOR, 0, "u", "s", "seed")
    bb = _power_obstacle(_sheet(tmp_path, block)).bbox
    assert bb == pytest.approx(bboxes_for_power_symbol_rotations(
        "+5V", _ANCHOR, lib_id="power:+5V")[0])


def test_hidden_value_claims_nothing(tmp_path, monkeypatch):
    """GND hides its Value; even with the lever on, moving the hidden anchor
    must not widen the box."""
    monkeypatch.setattr(parser_register, "SCORE_DRAWN_POWER_VALUE", True)
    block = emit_power_symbol("power:GND", "GND", _ANCHOR, 0, "u", "s", "seed",
                              outward=(1.0, 0.0))
    bb = _power_obstacle(_sheet(tmp_path, block)).bbox
    assert bb == pytest.approx(bboxes_for_power_symbol_rotations(
        "GND", _ANCHOR, lib_id="power:GND")[0])
