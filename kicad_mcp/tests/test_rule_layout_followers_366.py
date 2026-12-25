"""#366: an amplifier whose output goes straight to its minus input. The tie is a drawn wire, and
a ground that such an output makes has no ground symbol, for nothing on it is a source to KiCad."""
from __future__ import annotations

import copy

import pytest
from silkrein.authoring.authoring import build_project
from silkrein.parts.authoring.stock_symbols import stock_index
from silkrein.schematic.authoring.rule_layout import draw, net_use
from silkrein.schematic.authoring.rule_layout.connectivity import netcheck, pieces
from silkrein.schematic.authoring.rule_layout.counts import metrics
from silkrein.schematic.authoring.rule_layout.loops import way_between
from silkrein.schematic.authoring.sch_gd.verification.netlist import KICAD_CLI

from tests._circuits_366 import written

pytestmark = pytest.mark.skipif(
    not KICAD_CLI or "Amplifier_Operational:MCP6001-OT" not in stock_index(),
    reason="KiCad is not installed")
_AMP = "MCP6001 | Amplifier_Operational:MCP6001-OT | Package_TO_SOT_SMD:SOT-23-5"


def _splitter(out, low="V-", high="V+"):
    """Two resistors halve a supply and a follower gives the middle."""
    return written(f"""
U1 | {_AMP}
R1 | 100k
R2 | 100k
C1 | 10uF
C2 | 100nF
J1 | BAT | x2
J2 | OUT | x3
""", f"""
{high}: J1.1 U1.5 R1.1 C2.1 J2.1
{low}: J1.2 U1.2 R2.2 C1.2 C2.2 J2.3
HALF: R1.2 R2.1 C1.1 U1.3
{out}: U1.1 U1.4 J2.2
""")


#: The middle of the splitter is read by a second amplifier on the other side of it.
READ = written(f"""
U1 | {_AMP}
U2 | {_AMP}
R1 | 100k
R2 | 100k
R3 | 10k
R4 | 47k
C1 | 10uF
C2 | 100nF
J1 | BAT | x2
J2 | MIC | x3
""", """
VBAT: J1.1 U1.5 U2.5 R1.1 C2.1
GND: J1.2 U1.2 U2.2 R2.2 C1.2 C2.2
HALF: R1.2 R2.1 C1.1 U1.3
AGND: U1.1 U1.4 U2.3 J2.3
SIG: J2.1 R3.1
SUM: R3.2 R4.1 U2.4
OUT: R4.2 U2.1 J2.2
""")
#: A stage and a follower in one package, and nothing about a ground.
DUAL = written("""
U1 | TL072 | Amplifier_Operational:TL072 | Package_SO:SOIC-8_3.9x4.9mm_P1.27mm
R1 | 10k
R2 | 47k
R3 | 10k
C1 | 100nF
C2 | 100nF
J1 | PWR | x3
J2 | IN | x2
J3 | OUT | x2
""", """
V+: J1.1 U1.8 C1.1
GND: J1.2 C1.2 C2.2 U1.3 J2.2 J3.2 R3.2
V-: J1.3 U1.4 C2.1
SIG_IN: J2.1 R1.1
SUM: R1.2 R2.1 U1.2
STAGE1: U1.1 R2.2 U1.5
LINE_OUT: U1.7 U1.6 J3.1 R3.1
""")


def _drawn(spec):
    result = draw(spec)
    assert result.drawing is not None, result.report.declined
    assert netcheck(result.drawing) == set()
    return result


def _one_wire(d, *pins) -> bool:
    """Do drawn wires alone join the pins?"""
    at = {(r, q.num): q.at for r in d.parts for q in d.pins(r)}
    assert all(p in at for p in pins)
    piece = pieces(d)[0]
    return len({piece[p] for p in pins}) == 1


@pytest.mark.parametrize("out", ["0V", "GND", "AGND", "0V_ISO"])
def test_the_middle_of_a_split_supply_is_a_wire_whatever_its_name(out, tmp_path):
    """The board has no other ground, or this one has the name of the board's own."""
    spec = _splitter(out)
    d = _drawn(spec).drawing
    assert out not in {n for n, *_ in d.powers}
    assert out in {n for n, *_ in d.labels}
    assert _one_wire(d, ("U1", "1"), ("U1", "4"))
    r = build_project(spec, tmp_path, project_name="p", build_budget_seconds=60)
    assert r["sheet_layout"]["drawn_by"] == "rule", r["sheet_layout"]["reason"]
    assert r["schematic_erc"]["errors_by_type"] == {}


def test_the_middle_is_a_wire_beside_another_ground_too(tmp_path):
    spec = _splitter("0V", low="GND", high="+9V")
    assert {n for n, *_ in _drawn(spec).drawing.powers} == {"+9V", "GND"}
    r = build_project(spec, tmp_path, project_name="p", build_budget_seconds=60)
    assert r["sheet_layout"]["drawn_by"] == "rule", r["sheet_layout"]["reason"]
    assert r["schematic_erc"]["errors_by_type"] == {}


def test_a_followers_ground_that_a_chip_has_its_ground_pin_on_is_a_wire():
    """The follower drives it still; KiCad names the ground pin then, and not a symbol of ours."""
    spec = _splitter("AGND", low="GND", high="+9V")
    spec["parts"] += written("U2 | LM75B | Sensor_Temperature:LM75B | Package_SO:SOIC-8_3.9x4.9mm"
                             "_P1.27mm", "A: U2.1")["parts"]
    nets = {n["name"]: n["nodes"] for n in spec["nets"]}
    nets["+9V"].append(["U2", "8"])
    nets["AGND"].append(["U2", "4"])
    d = _drawn(spec).drawing
    assert "AGND" not in {n for n, *_ in d.powers}
    assert _one_wire(d, ("U1", "1"), ("U1", "4"))


@pytest.mark.parametrize(("spec", "amp", "out", "minus"), [
    (READ, "U1", "1", "4"), (DUAL, "U1B", "7", "6")], ids=["read", "dual"])
def test_a_followers_output_meets_its_own_minus_input_by_a_wire(spec, amp, out, minus):
    result = _drawn(spec)
    assert _one_wire(result.drawing, (amp, out), (amp, minus))
    assert next(r for r in result.report.rules if r.id == "O5").met


def test_a_followers_output_joined_by_name_is_a_miss_of_o5():
    """No wire of the net is left, and a name stands at each of its pins."""
    result = _drawn(DUAL)
    d = copy.copy(result.drawing)
    d.wires = [w for w in d.wires if w[0] != "LINE_OUT"]
    d.labels = [*(x for x in d.labels if x[0] != "LINE_OUT"),
                *(("LINE_OUT", q.at, "right") for r in d.parts for q in d.pins(r)
                  if q.net == "LINE_OUT")]
    assert netcheck(d) == set()
    told = next(r for r in result.check(d).rules if r.id == "O5")
    assert told.met is False
    assert "U1B pins 7, 6 on LINE_OUT are joined by name" in str(told)


def test_an_error_that_only_our_ground_symbol_makes_costs_the_sheet(tmp_path, monkeypatch):
    """Were the output's ground given a symbol, KiCad would call that symbol undriven."""
    monkeypatch.setattr(net_use._Uses, "_made", lambda *_a: False)
    r = build_project(_splitter("AGND"), tmp_path, project_name="p", build_budget_seconds=60)
    assert r["sheet_layout"]["drawn_by"] == "search"
    assert "ERC has errors" in r["sheet_layout"]["reason"]


#: A gain stage, a divider and a follower whose plus input is fed from the left.
CHAIN = written("""
U1 | TL072 | Amplifier_Operational:TL072 | Package_SO:SOIC-8_3.9x4.9mm_P1.27mm
R1 | 2.2k
R2 | 1k
R3 | 10k
R4 | 100k
R5 | 10k
J1 | IN | x2
J2 | OUT | x2
""", """
TRI: J1.1 R5.1
SUM: R5.2 U1.6 R4.1
REF: J2.2 U1.5
AMP: U1.7 R4.2 R3.1
GND: J1.2 R1.2
MID: R3.2 R1.1 U1.3
PULSE: U1.1 U1.2 R2.1
OUT: R2.2 J2.1
""")


def _o3(result, d):
    return next(r for r in result.check(d).rules if r.id == "O3")


@pytest.mark.parametrize("spec", [CHAIN, DUAL, READ], ids=["chain", "dual", "read"])
def test_no_wire_crosses_the_tie_of_a_follower(spec):
    """The tie goes round the side of the minus input, as a feedback through a part does (O3)."""
    result = _drawn(spec)
    assert _o3(result, result.drawing).met is True
    assert not metrics(result.drawing).get("crossing")


def test_a_wire_over_the_tie_of_a_follower_is_a_miss_of_o3():
    """And one over the way of the output to the next part is not."""
    result = _drawn(CHAIN)
    d = result.drawing
    at = {q.num: q.at for q in d.pins("U1A")}
    tie = way_between(d, "PULSE", at["1"], at["2"])
    on = {(q.ref, q.num): q.at for q in d.pins("R2")}["R2", "1"]
    away = [leg for leg in way_between(d, "PULSE", at["1"], on) if leg not in tie]

    def crossed(leg):
        (x0, y0), (x1, y1) = leg
        x, y, level = (x0 + x1) / 2, (y0 + y1) / 2, y0 == y1
        ends = ((x, y - 0.5), (x, y + 0.5)) if level else ((x - 0.5, y), (x + 0.5, y))
        out = copy.copy(d)
        out.wires = [*d.wires, ("MID", *ends)]
        return _o3(result, out)

    told = crossed(max(tie, key=lambda leg: abs(leg[0][0] - leg[1][0])))
    assert (told.met, told.findings) == (False, ("PULSE crosses MID at U1A",))
    assert away
    assert all(crossed(leg).met for leg in away)
