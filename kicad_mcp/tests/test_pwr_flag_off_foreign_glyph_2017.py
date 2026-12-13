"""SR-2017 — an injected PWR_FLAG must not be drawn into a foreign rail's glyph.

``_stage_flag_need`` (SR-319) gives a net that needs a driver flag and has no rail
glyph a standalone ``power:PWR_FLAG`` on the net's FIRST pin: on a short clear
stub when one of nine spots clears, else coincident with the pin — and that
fallback was taken unchecked.

The round-5 ``rs485_node`` sheet shows what that costs. ATmega328P's AVCC
(pin 18) sits 2.54 mm from the stacked VCC pins 4/6, whose ``+5V`` glyphs are
drawn on the pin tips. The caller posed the AVCC wire straight up out of pin 18
(``{"to": "U1.18"}``), which rules out the outward stubs; the neighbouring pins
rule out the lateral ones; so the flag fell back onto pin 18, its diamond
overlapping the ``+5V`` arrow — ``inter_net_power_symbol_overlap``, the
"rail-to-rail short" overlay. Listed once per ``+5V`` symbol it overlaps.

The fixture below is that sheet reduced to the MCU's supply corner (6 parts).
"""
from __future__ import annotations

import copy
from types import SimpleNamespace

import pytest

from kicad_mcp.authoring.sch.boundary_score import ViolationKind, score_schematic
from kicad_mcp.authoring.sch_gd import glue_stages_hygiene
from kicad_mcp.authoring.sch_gd.diagnostics import Diagnostics
from kicad_mcp.authoring.sch_gd.glue import _run_once
from kicad_mcp.authoring.sch_gd.layer1_geometry.flag_anchor import (
    flag_meets_foreign_glyph,
    reanchor_off_foreign_glyph,
)
from kicad_mcp.authoring.sch_gd.verification import golden
from kicad_mcp.authoring.sch_gd.verification import netlist as N

_C = "Capacitor_SMD:C_0603_1608Metric"
_STACK = ViolationKind.INTER_NET_POWER_SYMBOL_OVERLAP


def _mcu_supply_corner() -> dict:
    cap = {"value": "100nF", "symbol": "Device:C", "footprint": _C}
    parts = [
        {"ref": "U1", "value": "ATmega328P-A", "symbol": "MCU_Microchip_ATmega:ATmega328P-A",
         "footprint": "Package_QFP:TQFP-32_7x7mm_P0.8mm"},
        {"ref": "L1", "value": "600R@100MHz", "symbol": "Device:FerriteBead",
         "footprint": "Inductor_SMD:L_0603_1608Metric"},
        *({"ref": r, **cap} for r in ("C3", "C4", "C5", "C6")),
    ]
    nets = [
        {"name": "+5V", "nodes": [["U1", "4"], ["U1", "6"], ["C3", "1"], ["C4", "1"],
                                  ["L1", "1"]]},
        {"name": "AVCC", "nodes": [["L1", "2"], ["U1", "18"], ["C5", "1"]]},
        {"name": "AREF", "nodes": [["U1", "20"], ["C6", "1"]]},
        {"name": "GND", "nodes": [["U1", "3"], ["U1", "5"], ["U1", "21"], ["C3", "2"],
                                  ["C4", "2"], ["C5", "2"], ["C6", "2"]]},
    ]
    place = {"rotation": 0, "override": True}
    chain = {"override": True, "captions": True}
    draw = [
        {"place": "U1", "relative_to": "sheet", "side": "left", **place},
        {"place": "C3", "relative_to": "U1", "side": "above", "gap_mm": 7.62,
         "align": "pin:U1.20=C3.1", **place},
        {"place": "C4", "relative_to": "C3", "side": "right", "gap_mm": 5.08, **place},
        {"place": "L1", "relative_to": "U1", "side": "above", "gap_mm": 15.24,
         "align": "pin:U1.12=L1.1", "rotation": 270, "override": True},
        {"anchor": "U1.20", **chain, "chain": [{"gap_mm": 5.08}, {"shunt_down": "C6"}]},
        # the posed AVCC wire: out of the bead, past its cap, down into pin 18
        {"anchor": "L1.2", **chain, "chain": [
            {"gap_mm": 2.54}, {"shunt_down": "C5"}, {"to": "U1.18", "corner": "hv"}]},
    ]
    return {"board": {"layers": 2, "size_mm": [40, 30], "origin_mm": [0, 0]},
            "parts": parts, "nets": nets, "draw": draw}


def _emit(tmp_path, name: str = "t"):
    diag = Diagnostics()
    res = _run_once(_mcu_supply_corner(), diag=diag, label_outward_justify=True)
    sch = tmp_path / f"{name}.kicad_sch"
    sch.write_text(golden.serialize_shipped(copy.deepcopy(res)))   # it mutates
    score = score_schematic(sch, detect_net_merge=True, detect_overlay_short=True)
    return res, diag, [v for v in score.lethal if v.kind == _STACK]


@pytest.fixture(scope="module")
def emitted(tmp_path_factory):
    return _emit(tmp_path_factory.mktemp("i2017"))


def _avcc_flag(res):
    flags = [p for p in res.geometry.power_symbols
             if p.net == "AVCC" and p.lib == "power:PWR_FLAG"]
    assert len(flags) == 1, flags
    return flags[0]


def test_fixture_is_posed(emitted):
    _res, diag, _stack = emitted
    recs = [r for r in diag.records if r.component == "user_pose"
            and r.subject.startswith("draw[")]
    assert recs and {r.decision for r in recs} == {"posed"}, \
        sorted({(r.subject, r.decision) for r in recs if r.decision != "posed"})


def test_flag_is_not_drawn_into_the_foreign_rail_glyph(emitted):
    """The emitted sheet, scored as ``build_project``'s visual-short scan scores
    it: no rail-to-rail glyph overlap."""
    _res, _diag, stack = emitted
    assert stack == [], [v.description for v in stack]


def test_flag_moved_to_another_pin_of_its_own_net(emitted):
    """The repair is a re-anchor, on the record: off pin 18, onto a pin of AVCC."""
    res, diag, _stack = emitted
    recs = [r for r in diag.records if r.rule == "flag_off_foreign_glyph"]
    assert [(r.subject, r.decision) for r in recs] == [("AVCC", "reanchored")], recs
    assert "U1.18" in recs[0].rationale and "'+5V'" in recs[0].rationale
    flag = _avcc_flag(res)
    assert flag_meets_foreign_glyph(res.geometry.power_symbols, "AVCC", flag.sym_at) is None
    # still ON the net: at a pin of AVCC, or on a stub wire of AVCC ending there
    at = (round(flag.sym_at[0], 2), round(flag.sym_at[1], 2))
    on_net = {(round(p[0], 2), round(p[1], 2)) for w in res.geometry.wires
              if w.net == "AVCC" for p in (w.a, w.b)}
    assert at in on_net, (at, sorted(on_net))


def test_netlist_is_exact(emitted, tmp_path):
    res, _diag, _stack = emitted
    spec = _mcu_supply_corner()
    nl, _meta = N.emitted_netlist_kicadcli(res, tmp_path, "t", with_pro=True)
    ok, diff = N.compare(nl, N.spec_netlist(spec))
    assert ok, diff


def test_control_without_the_check_the_fixture_ships_the_overlap(tmp_path, monkeypatch):
    """The fixture is not vacuous: with the foreign-glyph check answering "clear"
    (the behaviour before SR-2017) the flag lands on pin 18 and the scan reports
    it — once per ``+5V`` symbol the flag overlaps."""
    monkeypatch.setattr(glue_stages_hygiene, "flag_meets_foreign_glyph",
                        lambda *_a, **_k: None)
    res, diag, stack = _emit(tmp_path, "control")
    assert not [r for r in diag.records if r.rule == "flag_off_foreign_glyph"]
    assert stack and all("'+5V'" in v.description and "'AVCC'" in v.description
                         for v in stack), [v.description for v in stack]
    # one finding per overlapped symbol — distinct item pairs, never a repeat
    assert len({v.items for v in stack}) == len(stack)
    assert flag_meets_foreign_glyph(
        res.geometry.power_symbols, "AVCC", _avcc_flag(res).sym_at) == "+5V"


# --- the two helpers ---------------------------------------------------------

def _sym(net, at, rotation=0.0, lib=None, flag_at=None):
    return SimpleNamespace(net=net, at=at, sym_at=at, rotation=rotation, lib=lib,
                           flag_at=flag_at)


def test_meets_a_foreign_rail_glyph_one_pin_pitch_away():
    assert flag_meets_foreign_glyph([_sym("+5V", (0.0, 0.0))], "AVCC", (2.54, 0.0)) == "+5V"


def test_same_net_glyph_is_not_foreign():
    assert flag_meets_foreign_glyph([_sym("AVCC", (0.0, 0.0))], "AVCC", (2.54, 0.0)) is None


def test_two_pitches_away_is_clear():
    assert flag_meets_foreign_glyph([_sym("+5V", (0.0, 0.0))], "AVCC", (5.08, 0.0)) is None


def test_a_glyph_turned_away_is_clear():
    """Footprints, not anchors: the same neighbour drawn at rot 90 extends away."""
    assert flag_meets_foreign_glyph(
        [_sym("+5V", (0.0, 0.0), rotation=90.0)], "AVCC", (2.54, 0.0)) is None


def test_meets_a_foreign_nets_destacked_flag():
    far = _sym("+5V", (40.0, 0.0), flag_at=(0.0, 0.0))
    assert flag_meets_foreign_glyph([far], "AVCC", (2.54, 0.0)) == "+5V"


def test_reanchor_takes_the_first_clear_pin_stub_before_coincident():
    syms = [_sym("+5V", (0.0, 0.0))]
    others = [("R1", "1", (2.54, 0.0), (0.0, -1.0)),      # still beside the glyph
              ("R2", "1", (30.0, 0.0), (0.0, -1.0)),
              ("R3", "1", (60.0, 0.0), (0.0, -1.0))]
    got = reanchor_off_foreign_glyph(syms, "AVCC", others, lambda _pin, _ow: None)
    assert got == ("R2", "1", (30.0, 0.0), (0.0, -1.0), None)
    got = reanchor_off_foreign_glyph(
        syms, "AVCC", others, lambda pin, _ow: (pin[0], pin[1] - 5.08))
    assert got == ("R1", "1", (2.54, 0.0), (0.0, -1.0), (2.54, -5.08))


def test_reanchor_gives_up_when_no_pin_is_clear():
    syms = [_sym("+5V", (0.0, 0.0))]
    others = [("R1", "1", (2.54, 0.0), (0.0, -1.0))]
    assert reanchor_off_foreign_glyph(syms, "AVCC", others, lambda _p, _o: None) is None
