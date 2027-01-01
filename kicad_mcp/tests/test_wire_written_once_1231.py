"""#1231 — no sheet holds the same wire twice.

Three recorded sheets did, from two steps:

* ``wire_tail.repose_on_stub`` drew the pin-to-label stub of a port label again when the
  label was already at the spot it was "moved" to (rc_snubber, mosfet_high_side_switch);
* ``serialize_emit`` wrote a power glyph's lead and then the routed wire the glyph had
  been parked along (tps61088: R2's GND at the far end of the run to R5).

A wire lying inside a longer one is a different thing and is not held here.
"""
from __future__ import annotations

import re
from collections import Counter

import pytest
from silkrein.parts.authoring.sch.symbol_catalog import SymbolCatalog
from silkrein.schematic.authoring.sch_gd import serialize_emit
from silkrein.schematic.authoring.sch_gd.ir import Geometry, LabelGlyph, PowerSym, WireSeg
from silkrein.schematic.authoring.sch_gd.layer1_geometry.wire_tail import repose_on_stub
from silkrein.schematic.authoring.sch_gd.serialize import serialize
from silkrein.schematic.authoring.sch_gd.verification import golden as gh

from kicad_mcp import sexpr


def _wires(text: str) -> Counter:
    """``{(end, end): copies}`` of every wire of a sheet, its two ends in one order."""
    out: Counter = Counter()
    for wire in sexpr.find_all(sexpr.loads(text), "wire"):
        ends = [(f"{float(p[1]):.4f}", f"{float(p[2]):.4f}")
                for p in sexpr.find_all(sexpr.first(wire, "pts"), "xy")]
        assert len(ends) == 2
        out[tuple(sorted(ends))] += 1
    return out


@pytest.mark.parametrize("folder", [gh.GOLDEN_DIR, gh.HIER_GOLDEN_DIR],
                         ids=["single", "hier"])
def test_no_recorded_sheet_holds_a_wire_twice(folder):
    sheets = {p.name: _wires(p.read_text()) for p in sorted(folder.glob("*.canon.sch"))}
    assert sum(map(len, sheets.values())) > 50, f"read no wires under {folder}"
    twice = {name: [w for w, n in wires.items() if n > 1] for name, wires in sheets.items()}
    assert not {k: v for k, v in twice.items() if v}


# --- the port label's stub ---------------------------------------------------

_PIN, _PORT = (154.94, 102.87), (157.48, 102.87)


@pytest.mark.parametrize("tips", [{_PIN: "EN"}, {}], ids=["live_tips", "no_tips"])
@pytest.mark.parametrize("flip", [False, True])
def test_a_label_already_at_its_port_gets_no_second_stub(tips, flip):
    a, b = (_PORT, _PIN) if flip else (_PIN, _PORT)
    lab = LabelGlyph(at=_PORT, net="EN")
    geo = Geometry(labels=[lab], wires=[WireSeg(a=a, b=b, net="EN")])
    # the pin one bit off, as the pipeline carries it
    repose_on_stub(geo, lab, (154.94000000000003, 102.87), _PORT, tips)
    assert lab.at == _PORT
    assert [(w.a, w.b) for w in geo.wires] == [(a, b)]


def test_another_nets_wire_there_does_not_stand_in_for_the_stub():
    lab = LabelGlyph(at=_PIN, net="EN")
    geo = Geometry(labels=[lab], wires=[WireSeg(a=_PIN, b=_PORT, net="FB")])
    repose_on_stub(geo, lab, _PIN, _PORT, {_PIN: "EN"})
    assert [w.net for w in geo.wires] == ["FB", "EN"]


# --- the power glyph's lead --------------------------------------------------

_TIP, _CORNER, _TOP = (127.0, 137.16), (116.84, 137.16), (116.84, 123.19)


def _sheet(run_net="GND", **glyph) -> Counter:
    geo = Geometry(
        wires=[WireSeg(a=_TOP, b=_CORNER, net="GND"),
               WireSeg(a=_CORNER, b=(127.0, 137.15999999999997), net=run_net)],
        power_symbols=[PowerSym(at=_TIP, net="GND", **glyph)])
    return _wires(serialize(geo, {}, SymbolCatalog(), paper="A4"))


def _key(a, b):
    return tuple(sorted((f"{x:.4f}", f"{y:.4f}") for x, y in (a, b)))


def test_a_lead_along_a_routed_wire_of_its_net_is_that_wire():
    sheet = _sheet(sym_at=_CORNER, stub=[_TIP, _CORNER])
    assert sheet == {_key(_TOP, _CORNER): 1, _key(_CORNER, _TIP): 1}


def test_only_the_leg_the_wire_draws_is_left_out():
    end = (116.84, 142.24)
    sheet = _sheet(sym_at=end, stub=[_TIP, _CORNER, end])
    assert sheet == {_key(_TOP, _CORNER): 1, _key(_CORNER, _TIP): 1, _key(_CORNER, end): 1}


def test_a_flag_lead_along_a_routed_wire_is_that_wire():
    sheet = _sheet(sym_at=_TIP, stub=[_TIP], flag_at=_CORNER, flag_stub=[_TIP, _CORNER])
    assert sheet == {_key(_TOP, _CORNER): 1, _key(_CORNER, _TIP): 1}


def test_a_moved_flags_lead_that_is_left_out_keeps_its_dot(monkeypatch):
    """#1239's dot where the flag's wire joins does not depend on who writes that wire."""
    monkeypatch.setattr(serialize_emit, "place_flag", lambda *a, **kw: (_TIP, 0, [_CORNER, _TIP]))
    geo = Geometry(wires=[WireSeg(a=_TOP, b=_CORNER, net="GND"),
                          WireSeg(a=_CORNER, b=_TIP, net="GND")],
                   power_symbols=[PowerSym(at=_CORNER, net="GND", sym_at=_CORNER)])
    text = serialize(geo, {}, SymbolCatalog(), paper="A4", turn_stacked_flags=True)
    assert _wires(text) == {_key(_TOP, _CORNER): 1, _key(_CORNER, _TIP): 1}
    assert re.findall(r"\(junction\s+\(at (\S+) (\S+?)\)", text) == [("116.8400", "137.1600")]


def test_a_lead_over_another_nets_wire_is_still_written():
    """That is a short, for the checks to see: nothing is hidden by leaving it out."""
    sheet = _sheet("FB", sym_at=_CORNER, stub=[_TIP, _CORNER])
    assert sheet[_key(_CORNER, _TIP)] == 2
