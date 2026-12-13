"""SR-2753 — a label that is costly to promote where it points is offered turned round.

``promote_one_label_per_net`` turns an existing label into the net's ``global_label``
with its pose copied. On solar_charger_full sheet_p1 the SHIELD pin's label sat on the
pin tip reading right, towards the receptacle's GND pin 7.62 mm away, and lay on the GND
glyphs there (``power_glyph_on_label``, LETHAL x3). The SR-2135 restub then moved those
glyphs to the cheapest spot, a stub drawn through the SHIELD pin's own tip
(``wire_through_foreign_pin`` + ``label_anchor_on_foreign_wire``): a sheet that reads as
SHIELD tied to GND. The space on the other side of the pin was empty.

A net with one label has no other label to promote, so the promotion was taken as it
stood (``costly``). Each label is now also offered pointing the other way, after every
label as it stands, so the scorer only sees a turned flag when none is free.

Only where the turn cannot read back over the label's own conductor — the scorer does
not price that for a flag. Unguarded, rp2040_flash_gpio's SWDIO flag turned across its
own header pin and the header body and scored free. So: on a pin tip of the net, not
back up that pin, not along a wire that leaves the tip.
"""
from __future__ import annotations

import re

from kicad_mcp.authoring.sch import one_global_label as ogl
from kicad_mcp.authoring.sch.emit import emit_label, emit_wire_segment

_U = "00000000-0000-4000-8000-{:012d}"
TIP = (10.16, 20.32)
DOWN, LEFT = (0.0, 1.0), (-1.0, 0.0)            # pin outward unit vectors, sheet axes


class _Net:
    name = "BUS0"
    nodes = (("J1", "1"),)


class _Circuit:
    nets = (_Net(),)


class _Part:
    at_mm = None            # no solved position: the emit shift stays (0, 0)


def _solve(monkeypatch, outward=DOWN):
    """``circuit / parts / catalog`` kwargs with J1.1's tip on :data:`TIP`, the pin
    running ``outward``; kicad-cli is not asked."""
    from kicad_mcp.authoring.sch import geometry
    monkeypatch.setattr(geometry, "pin_world_position", lambda part, pad, cat: TIP)
    monkeypatch.setattr(geometry, "pin_outward_unit", lambda part, pad, cat: outward)
    monkeypatch.setattr(ogl, "_netlist", lambda sch: None)
    monkeypatch.setattr(ogl, "_already_bare", lambda sch, circuit: None)
    return {"circuit": _Circuit(), "parts": {"J1": _Part()}, "catalog": object()}


def _sheet(tmp_path):
    """BUS0's one label sits on the end of a vertical run (a pin, in effect) and reads
    right. A wall of three foreign labels stands just beyond its text, reading left: the
    plain label clears them, the 3.35 mm longer flag does not. Left of the tip is empty."""
    blocks = [emit_wire_segment((TIP[0], 10.16), TIP, _U.format(1)),
              emit_label("BUS0", TIP, _U.format(100), justify="left", rotation_deg=0)]
    wall_x = TIP[0] + 10.16
    for i, y in enumerate((19.05, 20.32, 21.59), 200):
        blocks.append(emit_wire_segment((wall_x, y), (wall_x + 5.08, y), _U.format(i)))
        blocks.append(emit_label(f"WW{i}", (wall_x, y), _U.format(i + 50), justify="right",
                                 rotation_deg=180))
    sch = tmp_path / "s.kicad_sch"
    sch.write_text("(kicad_sch\n" + "".join(b + "\n" for b in blocks) + ")\n")
    return sch


def _flag(sch) -> tuple[int, str]:
    m = re.search(r'\(global_label "BUS0"\n(?:\t\t[^\n]*\n)*?\t\t\(at [-\d.]+ [-\d.]+ (\d+)\)\n'
                  r"(?:\t\t[^\n]*\n)*?\t\t\(effects \(font \(size 1\.27 1\.27\)\) "
                  r"\(justify (\w+)\)", sch.read_text())
    return int(m[1]), m[2]


def test_turned_is_the_emitters_pair_for_the_other_direction():
    assert ogl._turned(0, "left") == (180, "right")
    assert ogl._turned(180, "right") == (0, "left")
    assert ogl._turned(90, "left") == (270, "right")
    assert ogl._turned(270, "right") == (90, "left")
    # A pose the emitter does not write (the SR-2209 struck pose): justify alone.
    assert ogl._turned(180, "left") == (180, "right")
    assert ogl._turned(0, "right") == (0, "left")


def test_reads_is_the_way_the_text_runs():
    assert ogl._reads(0, "left") == (1, 0) and ogl._reads(180, "right") == (-1, 0)
    assert ogl._reads(90, "left") == (0, -1) and ogl._reads(270, "right") == (0, 1)
    assert ogl._reads(180, "left") == (1, 0)          # KiCad reads justify, not rotation


def test_turned_variants_come_after_every_label_as_it_stands(tmp_path):
    text = _sheet(tmp_path).read_text()
    variants = ogl._promotions(text, "BUS0", "bidirectional", [(*TIP, *DOWN)])
    poses = [re.search(r'\(global_label "BUS0"\n\t\t\(shape \w+\)\n\t\t\(at [-\d.]+ [-\d.]+ (\d+)',
                       v)[1] for v in variants]
    assert poses == ["0", "180"]
    # Without the net's pin tips nothing is turned: the count the promotion order uses.
    assert len(ogl._promotions(text, "BUS0", "bidirectional")) == 1


def test_no_turn_back_up_the_pin_or_along_a_wire_or_off_a_tip(tmp_path):
    text = _sheet(tmp_path).read_text()
    left = (-1, 0)
    assert ogl._may_turn(text, TIP, left, [(*TIP, *DOWN)])                 # beside the pin
    assert ogl._may_turn(text, TIP, left, [(*TIP, *LEFT)])                 # on along it
    assert not ogl._may_turn(text, TIP, left, [(*TIP, 1.0, 0.0)])          # back up the pin
    assert not ogl._may_turn(text, TIP, left, [])                          # the solve unknown
    assert not ogl._may_turn(text, (TIP[0], 10.16), left, [(*TIP, *DOWN)])  # not a pin tip
    wired = text.replace(")\n", ")\n" + emit_wire_segment(TIP, (TIP[0] - 5.08, TIP[1]),
                                                           _U.format(9)) + "\n", 1)
    assert not ogl._may_turn(wired, TIP, left, [(*TIP, *DOWN)])            # along its wire


def test_a_flag_that_costs_where_it_points_is_turned(tmp_path, monkeypatch):
    kw = _solve(monkeypatch)
    sch = _sheet(tmp_path)
    rep = ogl.promote_one_label_per_net(sch, {"BUS0": "bidirectional"}, **kw)
    assert rep["promoted"] == ["BUS0"] and rep["added"] == [] and rep["costly"] == []
    assert _flag(sch) == (180, "right")
    assert rep["lex_after"] <= rep["lex_before"]


def test_a_turn_back_over_the_labels_own_pin_is_never_offered(tmp_path, monkeypatch):
    """rp2040_flash_gpio's SWDIO: the pin runs the way the turned text would. The flag
    ships where the label pointed and the report says it cost."""
    kw = _solve(monkeypatch, outward=(1.0, 0.0))
    sch = _sheet(tmp_path)
    rep = ogl.promote_one_label_per_net(sch, {"BUS0": "bidirectional"}, **kw)
    assert [c["net"] for c in rep["costly"]] == ["BUS0"]
    assert _flag(sch) == (0, "left")


def test_off_the_flag_ships_where_the_label_pointed_and_costs(tmp_path, monkeypatch):
    kw = _solve(monkeypatch)
    monkeypatch.setattr(ogl, "TURNED_PROMOTIONS", False)
    sch = _sheet(tmp_path)
    rep = ogl.promote_one_label_per_net(sch, {"BUS0": "bidirectional"}, **kw)
    assert [c["net"] for c in rep["costly"]] == ["BUS0"]
    assert _flag(sch) == (0, "left")


def test_a_free_promotion_is_not_turned(tmp_path, monkeypatch):
    """No wall: the label is free as it stands and the turned variant is never scored."""
    kw = _solve(monkeypatch)
    sch = tmp_path / "s.kicad_sch"
    sch.write_text("(kicad_sch\n" + emit_wire_segment((TIP[0], 10.16), TIP, _U.format(1)) + "\n"
                   + emit_label("BUS0", TIP, _U.format(100), justify="left", rotation_deg=0)
                   + "\n)\n")
    scored = []
    real = ogl._lex
    monkeypatch.setattr(ogl, "_lex", lambda t, *a: scored.append(t) or real(t, *a))
    rep = ogl.promote_one_label_per_net(sch, {"BUS0": "bidirectional"}, **kw)
    assert rep["promoted"] == ["BUS0"] and rep["costly"] == []
    assert _flag(sch) == (0, "left")
    turned = re.compile(r'\(global_label "BUS0"\n\t\t\(shape \w+\)\n\t\t\(at [-\d.]+ [-\d.]+ 180')
    assert not any(turned.search(t) for t in scored)


def test_the_lever_ships_on():
    assert ogl.TURNED_PROMOTIONS is True
