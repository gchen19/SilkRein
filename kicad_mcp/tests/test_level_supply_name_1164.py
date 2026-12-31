"""#1164 — a supply name that is drawn level at a lying symbol is scored where it is drawn.

KiCad adds the angle of a field to that of its symbol. The search engine writes the name at 0, so it
turns with the glyph; the rule layout writes it at 90 at a lying one, so it reads level. The scorer
took every name to turn: a level ``+VSYS`` got a box as tall as the name is long, and the supplies
on neighbouring connector pins were called overlapping.

* level names one pin apart touch nothing; what does touch is still found;
* the box covers what KiCad draws;
* ``refine_region`` tries other angles by the boxes that the written file then has;
* a name that turns with its glyph, a hidden one and ``GND`` keep the box of the table.
"""
from __future__ import annotations

import pytest
from silkrein.schematic import schematic_refine
from silkrein.schematic.authoring.sch import power_symbols
from silkrein.schematic.authoring.sch.boundary_score import score_schematic
from silkrein.schematic.authoring.sch.label_geometry import bboxes_for_power_symbol_rotations
from silkrein.schematic.authoring.sch.obstacle_pool import Kind
from silkrein.schematic.authoring.sch.obstacle_pool_parser import build_pool_from_sch

OVERLAP = "inter_net_power_symbol_overlap"
ON_LABEL = "power_glyph_on_label"
X, Y, PITCH = 101.6, 50.8, 2.54
UUID = "00000000-0000-4000-8000-0000000000{:02}"


def _supply(n, net, y, *, deg=90, rot=90, lib="power:VCC", x=X, **more):
    """A supply symbol whose arrow points left at rotation 90; the middle of its name is 3.5 mm
    plus half its length away, where the rule layout puts it."""
    reach = 3.5 + 0.6 * len(net)
    at = {90: (x - reach, y), 270: (x + reach, y), 0: (x, y - reach), 180: (x, y + reach)}[rot]
    return power_symbols.emit_power_symbol(
        lib, net, (x, y), rot, UUID.format(n), "s", str(n), value_at=at, value_deg=deg, **more)


def _sheet(tmp_path, *items):
    sch = tmp_path / "p.kicad_sch"
    sch.write_text('(kicad_sch (version 20250114) (generator "t") (paper "A4") (lib_symbols)\n'
                   + "\n".join(items) + ")\n")
    return sch


def _lethal(sch):
    return sorted(v.kind.value for v in score_schematic(sch, detect_overlay_short=True).lethal)


def _box(sch):
    glyph, = build_pool_from_sch(sch).iter_kind(Kind.POWER_SYMBOL)
    return glyph.bbox


def test_supplies_on_neighbouring_pins_do_not_overlap(tmp_path):
    rows = [_supply(n, net, Y + n * PITCH)
            for n, net in enumerate(("+5V", "+VSYS", "+3V0_Display"))]
    assert OVERLAP not in _lethal(_sheet(tmp_path, *rows))


def test_a_ground_symbol_beside_a_supply_does_not_overlap_it(tmp_path):
    ground = _supply(2, "GND", Y + PITCH, lib="power:GND", rot=270, deg=0)
    assert OVERLAP not in _lethal(_sheet(tmp_path, _supply(1, "+3V0_Display", Y), ground))


@pytest.mark.parametrize(("deg", "apart"), [(90, 1.27), (0, PITCH)],
                         ids=["level names half a step apart", "names that turn with the glyph"])
def test_what_does_overlap_is_still_lethal(tmp_path, deg, apart):
    rows = [_supply(n, net, Y + n * apart, deg=deg) for n, net in enumerate(("+5V", "+VSYS"))]
    assert OVERLAP in _lethal(_sheet(tmp_path, *rows))


@pytest.mark.parametrize(("apart", "found"), [(PITCH, False), (0.0, True)])
def test_a_label_is_hit_by_the_arrow_only_where_the_arrow_is(tmp_path, apart, found):
    label = (f'(hierarchical_label "FT_RST" (shape bidirectional) (at {X} {Y + apart} 180)'
             ' (effects (font (size 1.27 1.27)) (justify right))'
             ' (uuid "00000000-0000-4000-8000-000000000201"))')
    sch = _sheet(tmp_path, _supply(1, "+3V0_Display", Y), label)
    assert (ON_LABEL in _lethal(sch)) is found


@pytest.mark.parametrize("rot", [90, 270])
def test_the_box_holds_the_arrow_and_the_level_name(tmp_path, rot):
    net, way = "+3V0_Display", -1 if rot == 90 else 1
    x0, y0, x1, y1 = _box(_sheet(tmp_path, _supply(1, net, Y, rot=rot)))
    near, far = sorted((x0, x1), key=lambda x: abs(x - X))
    assert near == pytest.approx(X)
    assert way * (far - X) > 3.5 + 0.9 * len(net)        # the name lies along the row ...
    # ... and is lower than the arrow is wide
    assert y0 == pytest.approx(Y - PITCH / 2)
    assert y1 == pytest.approx(Y + PITCH / 2)


@pytest.mark.parametrize("rot", [90, 270])
@pytest.mark.parametrize("to", [0, 90, 180, 270])
def test_the_box_of_another_angle_is_that_of_the_turned_symbol(tmp_path, rot, to):
    """``refine_region`` writes only the angle of the symbol; the name keeps its place."""
    sch = _sheet(tmp_path, _supply(1, "+VSYS", Y, rot=rot))
    glyph, = build_pool_from_sch(sch).iter_kind(Kind.POWER_SYMBOL)
    here = f"(at {X:.4f} {Y:.4f} {rot})"
    assert sch.read_text().count(here) == 1
    sch.write_text(sch.read_text().replace(here, f"(at {X:.4f} {Y:.4f} {to})"))
    assert glyph.bbox_at_rotation[to] == pytest.approx(_box(sch))


def test_refine_region_reports_the_score_of_the_file_it_writes(tmp_path, monkeypatch):
    """The quick way of ``refine_region`` and the one that reads the sheet again agree."""
    reports = {}
    for way in ("quick", "slow"):
        (tmp_path / way).mkdir()
        sch = _sheet(tmp_path / way, _supply(1, "+VSYS", Y - 1.27, x=X + 5.08),
                     _supply(2, "+5V", Y, rot=0, deg=0))
        if way == "slow":
            monkeypatch.setattr(schematic_refine, "_try_attach_obstacles", lambda *_a: False)
        got = schematic_refine.refine_region(str(sch), X - 10, Y - 10, X + 10, Y + 10)
        reports[way] = got["moves"], got["before"], got["after"], sch.read_bytes()
        assert got["n_moves"], "or this shows nothing"
    assert reports["quick"] == reports["slow"]


@pytest.mark.parametrize(("net", "lib", "deg", "more"), [
    ("+VSYS", "power:VCC", 0, {}),
    ("+VSYS", "power:VCC", 90, {"show_value": False}),
    ("GND", "power:GND", 90, {"show_value": True}),
    ("+VSYS", "power:PWR_FLAG", 90, {"show_value": True}),
])
@pytest.mark.parametrize("rot", [0, 90, 180, 270])
def test_every_other_box_is_the_one_of_the_table(tmp_path, net, lib, deg, more, rot):
    sch = _sheet(tmp_path, _supply(1, net, Y, rot=rot, lib=lib, deg=deg, **more))
    table = bboxes_for_power_symbol_rotations(net, (X, Y), lib_id=lib)
    assert _box(sch) == pytest.approx(table[rot])
