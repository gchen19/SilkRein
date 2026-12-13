"""SR-1970 — a power rail must not be drawn across a wire the caller posed.

``_rail_power_net`` joins a clean 2-pin power group with a short rail and one
symbol. Whether the rail is "clear" is the router's word, and the router's
obstacle set is bodies and foreign pin tips — never the wires already on the
sheet. A rail laid across a wire the ROUTER drew is undone downstream
(``resolve_wire_crossings`` reroutes the signal run). That pass skips power nets
and, since SR-1855, the nets a ``draw`` pose owns — so a rail across a POSED wire
is a crossing nothing can take back.

The round-4 ``afe4ch`` sheet shows it: four identical posed op-amp rows. On
rows 1-3 the shunt cap's and the gain resistor's ground pins cluster with the
NEXT row's clamp-diode pin — three pins, so no rail, a glyph per pin. The last
row has no next row: exactly two pins, a rail, and that rail crossed the
feedback leg the caller drew (the sheet's ``inter_net_wire_crossing``).

The fixture below is that sheet reduced to the four rows.
"""
from __future__ import annotations

import pytest

from kicad_mcp.authoring.multi_unit_gate import expand_single_entry_multi_unit
from kicad_mcp.authoring.sch_gd.diagnostics import Diagnostics
from kicad_mcp.authoring.sch_gd.glue import _run_once
from kicad_mcp.authoring.sch_gd.ir import Geometry, WireSeg
from kicad_mcp.authoring.sch_gd.layer1_geometry import routing
from kicad_mcp.authoring.sch_gd.layer1_geometry.wire_hygiene import (
    emitted_segments,
    wire_cross_different_net,
)
from kicad_mcp.authoring.sch_gd.verification import netlist as N

_R = "Resistor_SMD:R_0603_1608Metric"
_C = "Capacitor_SMD:C_0603_1608Metric"
# (non-inverting input, inverting input, output) pad of each MCP6004 unit
_UNIT_PINS = [("3", "2", "1"), ("5", "6", "7"), ("10", "9", "8"), ("12", "13", "14")]


def _row(k: int) -> dict:
    """The refs of row ``k`` (0-based), numbered as on afe4ch."""
    r, c = 4 * k, 2 * k
    return {"r_in": f"R{r + 1}", "r_fb": f"R{r + 2}", "r_g": f"R{r + 3}",
            "r_out": f"R{r + 4}", "c_in": f"C{c + 1}", "c_out": f"C{c + 2}",
            "d": f"D{k + 2}"}


def _four_rows() -> dict:
    parts = [
        {"ref": "U1", "value": "MCP6004", "symbol": "Amplifier_Operational:MCP6004",
         "footprint": "Package_SO:SOIC-14_3.9x8.7mm_P1.27mm"},
        {"ref": "J1", "value": "ANALOG_IN", "symbol": "Connector_Generic:Conn_01x05",
         "footprint": "Connector_PinHeader_2.54mm:PinHeader_1x05_P2.54mm_Vertical",
         "role": "connector"},
        {"ref": "C9", "value": "100nF", "symbol": "Device:C", "footprint": _C},
    ]
    nets, draw = [], [{"place": "J1", "relative_to": "sheet", "side": "left", "rotation": 0}]
    gnd = [["J1", "5"], ["U1", "11"], ["C9", "2"]]
    v33 = [["U1", "4"], ["C9", "1"]]
    for k, (p, n, o) in enumerate(_UNIT_PINS):
        w, i = _row(k), k + 1
        parts += [{"ref": w[x], "value": "10k", "symbol": "Device:R", "footprint": _R}
                  for x in ("r_in", "r_fb", "r_g", "r_out")]
        parts += [{"ref": w[x], "value": "100nF", "symbol": "Device:C", "footprint": _C}
                  for x in ("c_in", "c_out")]
        parts.append({"ref": w["d"], "value": "BAT54S", "symbol": "Diode:BAT54S",
                      "footprint": "Package_TO_SOT_SMD:SOT-23"})
        nets += [
            {"name": f"AIN{i}_RAW", "nodes": [["J1", str(i)], [w["r_in"], "1"]]},
            {"name": f"AIN{i}_F", "nodes": [[w["r_in"], "2"], [w["c_in"], "1"],
                                            ["U1", p], [w["d"], "3"]]},
            {"name": f"FB{i}", "nodes": [["U1", n], [w["r_fb"], "2"], [w["r_g"], "1"]]},
            {"name": f"AMP{i}", "nodes": [["U1", o], [w["r_fb"], "1"], [w["r_out"], "1"]]},
            {"name": f"ADC{i}", "nodes": [[w["r_out"], "2"], [w["c_out"], "1"]]},
        ]
        gnd += [[w["r_g"], "2"], [w["c_in"], "2"], [w["c_out"], "2"], [w["d"], "1"]]
        v33.append([w["d"], "2"])
        draw.append({"place": f"U1#u{i}", "override": True, "rotation": 0,
                     **({"relative_to": "J1", "side": "right", "gap_mm": 45.72,
                         "align": "pin:J1.1=U1.3"} if k == 0 else
                        {"relative_to": f"U1#u{k}", "side": "below", "gap_mm": 27.94})})
    for k, (p, _n, _o) in enumerate(_UNIT_PINS):
        w = _row(k)
        draw.append({"place": w["d"], "relative_to": f"U1#u{k + 1}", "side": "above",
                     "gap_mm": 5.08, "align": f"pin:U1.{p}={w['d']}.1", "rotation": 0,
                     "mirror": "y"})
    draw += [{"place": "U1#u5", "relative_to": "U1#u1", "side": "right", "gap_mm": 60.96,
              "rotation": 0},
             {"place": "C9", "relative_to": "U1#u5", "side": "right", "gap_mm": 5.08,
              "rotation": 0}]
    for k, (p, n, o) in enumerate(_UNIT_PINS):
        w = _row(k)
        draw += [
            {"anchor": f"U1.{p}", "override": True, "captions": True, "chain": [
                {"gap_mm": 7.62},
                {"branch": [[{"series": w["r_in"], "gap_mm": 2.54}, {"label": True}],
                            [{"shunt_down": w["c_in"]}],
                            [{"to": f"{w['d']}.3", "corner": "vh"}]]}]},
            {"anchor": f"U1.{o}", "override": True, "captions": True, "chain": [
                {"gap_mm": 2.54},
                {"branch": [[{"series": w["r_out"], "gap_mm": 5.08},
                             {"shunt_down": w["c_out"]}],
                            [{"shunt_down": w["r_fb"], "drop_mm": 13.97}]]}]},
            {"anchor": f"U1.{n}", "override": True, "captions": True, "chain": [
                {"gap_mm": 1.27},
                {"branch": [[{"shunt_down": w["r_g"]}],
                            [{"to": f"{w['r_fb']}.2", "corner": "vh", "jog_mm": -2.54}]]}]},
        ]
    nets += [{"name": "+3V3", "nodes": v33}, {"name": "GND", "nodes": gnd}]
    return {"board": {"layers": 2, "size_mm": [60, 42], "origin_mm": [0, 0]},
            "parts": parts, "nets": nets, "draw": draw}


@pytest.fixture(scope="module")
def emitted():
    # the build's own SR-1862 step: one MCP6004 entry -> one per unit (``U1#u1``…)
    spec, _warnings = expand_single_entry_multi_unit(_four_rows())
    diag = Diagnostics()
    res = _run_once(spec, diag=diag, label_outward_justify=True)
    return spec, res, diag


def _ground_treatment(res, k: int) -> list:
    """Row ``k``'s ground drawing in its op-amp unit's frame: the GND symbols and
    GND wires in the window below-left of the unit, where the chains put the
    shunt cap (pin 2 at (-15.24, 5.08)) and the gain resistor ((-8.89, 10.16))."""
    ox, oy = res.positions[f"U1#u{k + 1}"][0]

    def rel(xy):
        return (round(xy[0] - ox, 2), round(xy[1] - oy, 2))

    def mine(xy):
        x, y = rel(xy)
        return -20.0 <= x <= -5.0 and 0.0 <= y <= 15.0

    out = [("sym", rel(p.at), rel(p.sym_at)) for p in res.geometry.power_symbols
           if p.net == "GND" and mine(p.at)]
    out += [("wire", *sorted((rel(s.a), rel(s.b)))) for s in res.geometry.wires
            if s.net == "GND" and (mine(s.a) or mine(s.b))]
    return sorted(out)


def test_all_draw_entries_posed(emitted):
    """The fixture is the issue's: every entry posed, nothing drifted."""
    _spec, _res, diag = emitted
    recs = [r for r in diag.records if r.component == "user_pose"
            and r.subject.startswith("draw[")]
    assert recs and {r.decision for r in recs} == {"posed"}, \
        sorted({(r.subject, r.decision) for r in recs if r.decision != "posed"})


def test_the_last_row_gets_the_same_ground_treatment_as_the_others(emitted):
    """Four identical rows, four identical ground drawings: a glyph on the
    shunt cap's pin and one on the gain resistor's — on the last row too."""
    _spec, res, _diag = emitted
    rows = [_ground_treatment(res, k) for k in range(4)]
    assert [(kind, at) for kind, at, _ in rows[0]] == [
        ("sym", (-15.24, 5.08)), ("sym", (-8.89, 10.16))], rows[0]
    assert rows[1] == rows[0] and rows[2] == rows[0]
    assert rows[3] == rows[0], f"row 4 {rows[3]} != row 1 {rows[0]}"


def test_no_power_wire_crosses_a_posed_wire(emitted):
    """The lethal the bus caused: zero different-net crossings on the sheet."""
    _spec, res, diag = emitted
    assert wire_cross_different_net(emitted_segments(res.geometry)) == 0
    vetoes = [r for r in diag.records if r.component == "power_rail"
              and r.rule == "rail_meets_posed_wire"]
    assert len(vetoes) == 1 and vetoes[0].subject == "GND" and "FB4" in vetoes[0].rationale


def test_netlist_is_exact(emitted, tmp_path):
    spec, res, _diag = emitted
    nl, _meta = N.emitted_netlist_kicadcli(res, tmp_path, "t", with_pro=True)
    ok, diff = N.compare(nl, N.spec_netlist(spec))
    assert ok, diff


# --- the veto itself -------------------------------------------------------

_FB = WireSeg(a=(97.79, 463.55), b=(97.79, 478.79), net="FB4")       # the posed leg
_RAIL = [((93.98, 466.09), (93.98, 471.17)), ((93.98, 471.17), (100.33, 471.17))]


def _geom(*wires, posed=("FB4", "SIG")) -> Geometry:
    return Geometry(wires=list(wires), posed_nets=frozenset(posed))


def test_veto_fires_on_the_measured_crossing():
    """afe4ch's own numbers: the C7.2 -> R15.2 rail against the FB4 leg."""
    assert routing._rail_meets_posed_wire(_RAIL, _geom(_FB), "GND") == (_RAIL[1], _FB)


def test_veto_ignores_the_rails_own_net_and_clear_wires():
    own = WireSeg(a=_FB.a, b=_FB.b, net="GND")
    away = WireSeg(a=(110.0, 463.55), b=(110.0, 478.79), net="FB4")
    assert routing._rail_meets_posed_wire(_RAIL, _geom(own, away), "GND") is None
    assert routing._rail_meets_posed_wire(_RAIL, _geom(), "GND") is None


def test_veto_is_scoped_to_posed_nets():
    """A wire the ROUTER drew is ``resolve_wire_crossings``' to move — the veto
    leaves it alone, so a sheet with no ``draw`` chains is byte-identical."""
    assert routing._rail_meets_posed_wire(_RAIL, _geom(_FB, posed=()), "GND") is None
    assert routing._rail_meets_posed_wire(_RAIL, _geom(_FB, posed=("OTHER",)), "GND") is None


@pytest.mark.parametrize("wire", [
    # collinear ON the rail's horizontal run — a drawn-over pair of nets
    WireSeg(a=(95.25, 471.17), b=(105.41, 471.17), net="SIG"),
    # a posed wire ENDING on the rail (T) — KiCad would bond the two nets
    WireSeg(a=(96.52, 471.17), b=(96.52, 480.06), net="SIG"),
    # the rail's corner landing on a posed wire's end
    WireSeg(a=(88.9, 471.17), b=(93.98, 471.17), net="SIG"),
])
def test_veto_fires_on_overlap_and_touch(wire):
    assert routing._rail_meets_posed_wire(_RAIL, _geom(wire), "GND") is not None
