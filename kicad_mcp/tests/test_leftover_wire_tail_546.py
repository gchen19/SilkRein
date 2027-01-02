"""#546 — no leftover wire stub (KiCad ERC ``unconnected_wire_endpoint``) from the two
passes that vacated a wire's end and left the wire.

Both shipped on the ``mcu`` sheet of a small ESP32-S3 node. The two reduced specs below
are those sheets cut to the fewest parts that still failed on main:

* ``orthogonalize_wires``: refine nudges C8 a grid step, the dragged GND end becomes a
  diagonal, and the L rebuilt for it runs back over the GND trunk. The trunk kept its
  old end, one grid step past the corner.
* ``place_port_labels``: the slide runs I2C_SDA's label out on a long stub, the port
  pass re-poses it nearer the pin on a new stub, and the long one stayed.

The wire that goes may never carry a connection, so each sheet's netlist is compared
with the spec's, and the unit rows walk the cases in which the end must stay.
"""
from __future__ import annotations

import pytest
from silkrein.schematic.authoring.sch.obstacle_pool_parser import build_pool_from_sch
from silkrein.schematic.authoring.sch.unconnected_wire_endpoint import (
    detect_unconnected_wire_endpoints,
)
from silkrein.schematic.authoring.sch_gd.glue import _run_once, run_on_spec
from silkrein.schematic.authoring.sch_gd.ir import Geometry, LabelGlyph, PowerSym, WireSeg
from silkrein.schematic.authoring.sch_gd.layer1_geometry.wire_cleanup import (
    dedup_collinear,
    orthogonalize_wires,
)
from silkrein.schematic.authoring.sch_gd.layer1_geometry.wire_tail import (
    repose_on_stub,
    retract_tail,
)
from silkrein.schematic.authoring.sch_gd.serialize import serialize_to_file
from silkrein.schematic.authoring.sch_gd.verification import netlist as NL

_ESP = {"value": "ESP32-S3-WROOM-1", "symbol": "RF_Module:ESP32-S3-WROOM-1",
        "footprint": "RF_Module:ESP32-S3-WROOM-1"}

#: The reset leg: chip, reset cap, reset button.
RESET_LEG = {
    "parts": [
        {"ref": "U4", **_ESP},
        {"ref": "C8", "value": "1uF", "symbol": "Device:C", "footprint": "0603"},
        {"ref": "SW2", "value": "RESET", "symbol": "Switch:SW_Push",
         "footprint": "Button_Switch_SMD:SW_SPST_TL3342"},
    ],
    "nets": [
        {"name": "GND", "nodes": [["U4", "41"], ["C8", "2"], ["SW2", "2"]]},
        {"name": "CHIP_EN", "nodes": [["C8", "1"], ["SW2", "1"], ["U4", "3"]]},
    ],
}

#: The chip and three of its single-pin interface nets, two of them cross-sheet flags.
PORT_COLUMN = {
    "parts": [{"ref": "U3", **_ESP}],
    "nets": [
        {"name": "STRAP_IO3", "nodes": [["U3", "15"]]},
        {"name": "I2C_SDA_3V3", "nodes": [["U3", "12"]], "pwr_flag": False},
        {"name": "I2C_SCL_3V3", "nodes": [["U3", "17"]], "pwr_flag": False},
    ],
}


def _check(res, spec, tmp_path):
    out = tmp_path / "sheet.kicad_sch"
    serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4",
                      driven_power_nets=res.driven_power_nets)
    free = detect_unconnected_wire_endpoints(build_pool_from_sch(out))
    assert not free, [v.description for v in free]
    ok, detail = NL.compare(NL.emitted_netlist_inprocess(res, spec), NL.spec_netlist(spec))[:2]
    assert ok, detail


def test_reset_leg_ships_no_stub(tmp_path):
    """The default build — full lever selection — of the reduced sheet."""
    _check(run_on_spec(RESET_LEG), RESET_LEG, tmp_path)


def test_port_column_ships_no_stub(tmp_path):
    res = _run_once(PORT_COLUMN, port_labels=True,
                    hex_label_nets=frozenset({"I2C_SDA_3V3", "I2C_SCL_3V3"}))
    _check(res, PORT_COLUMN, tmp_path)


# --- the two passes, on the measured coordinates ------------------------------------

def _segs(g):
    return {tuple(sorted((tuple(w.a), tuple(w.b)))) for w in g.wires}


TRUNK, CORNER, PIN = (87.63, 146.05), (95.25, 146.05), (93.98, 144.78)


def _nudged(**kw):
    g = Geometry()
    g.wires += [WireSeg(a=TRUNK, b=CORNER, net="GND"), WireSeg(a=CORNER, b=PIN, net="GND")]
    for name, items in kw.items():
        getattr(g, name).extend(items)
    return g


def test_a_leg_back_over_its_trunk_takes_the_tail_with_it():
    g = _nudged()
    orthogonalize_wires(g, pin_net_at={TRUNK: "GND", PIN: "GND"})
    dedup_collinear(g)
    assert _segs(g) == {(TRUNK, (93.98, 146.05)), (PIN, (93.98, 146.05))}


@pytest.mark.parametrize("held", [
    {"labels": [LabelGlyph(at=CORNER, net="GND")]},
    {"no_connects": [CORNER]},
    {"power_symbols": [PowerSym(at=CORNER, net="GND")]},
    {"power_symbols": [PowerSym(at=(95.25, 140.97), net="GND",
                                stub=[(95.25, 140.97), (95.25, 148.59)])]},
    {"wires": [WireSeg(a=CORNER, b=(95.25, 151.13), net="GND")]},
    {"wires": [WireSeg(a=(95.25, 140.97), b=(95.25, 151.13), net="GND")]},
    {"wires": [WireSeg(a=CORNER, b=(95.25, 151.13), net="XTAL:U1")]},
], ids=["label", "no_connect", "glyph", "on_stub", "wire_end", "mid_span", "other_name"])
def test_an_end_something_holds_stays(held):
    g = _nudged(**held)
    orthogonalize_wires(g, pin_net_at={TRUNK: "GND", PIN: "GND"})
    dedup_collinear(g)
    assert ((93.98, 146.05), CORNER) in _segs(g)


def test_an_end_on_a_pin_stays():
    g = _nudged()
    orthogonalize_wires(g, pin_net_at={TRUNK: "GND", PIN: "GND", CORNER: "GND"})
    dedup_collinear(g)
    assert ((93.98, 146.05), CORNER) in _segs(g)


U_PIN, SLID, PORT = (113.03, 107.95), (100.33, 107.95), (110.49, 107.95)


def _slid(*extra):
    lab = LabelGlyph(at=SLID, net="SDA")
    g = Geometry()
    g.labels.append(lab)
    g.wires += [WireSeg(a=U_PIN, b=SLID, net="SDA"), *extra]
    return g, lab


def test_a_label_reposed_nearer_its_pin_takes_its_old_stub_back():
    g, lab = _slid()
    repose_on_stub(g, lab, U_PIN, PORT, {U_PIN: "SDA"})
    assert lab.at == PORT
    assert [_segs(g), len(g.wires)] == [{(PORT, U_PIN)}, 1]


def test_a_label_reposed_farther_out_keeps_both_wires():
    """The old end is on the new stub: nothing is free, nothing is touched."""
    g, lab = _slid()
    repose_on_stub(g, lab, U_PIN, (97.79, 107.95), {U_PIN: "SDA"})
    assert _segs(g) == {(SLID, U_PIN), ((97.79, 107.95), U_PIN)}


def test_the_old_stub_is_cut_only_back_to_what_still_uses_it():
    """A same-net branch off the old stub keeps the copper up to its tee."""
    tee = (105.41, 107.95)
    g, lab = _slid(WireSeg(a=tee, b=(105.41, 113.03), net="SDA"))
    repose_on_stub(g, lab, U_PIN, PORT, {U_PIN: "SDA", (105.41, 113.03): "SDA"})
    assert (tee, U_PIN) in _segs(g)
    assert not any(SLID in s for s in _segs(g))


def test_a_bent_stub_goes_whole():
    g = Geometry()
    g.wires += [WireSeg(a=(0.0, 0.0), b=(5.08, 0.0), net="A"),
                WireSeg(a=(5.08, 0.0), b=(5.08, 5.08), net="A")]
    assert retract_tail(g, "A", (5.08, 5.08), [(0.0, 0.0)]) == 2
    assert g.wires == []


def test_without_the_pin_map_nothing_is_taken_back():
    g = _nudged()
    orthogonalize_wires(g)
    dedup_collinear(g)
    assert ((93.98, 146.05), CORNER) in _segs(g)


# --- the pick the clean candidate used to open ---------------------------------------

def test_a_rung_that_gains_nothing_shipped_is_declined(monkeypatch):
    """Tie in every shipped lens declines; a gain in one, another rung or an
    unmeasurable lens does not."""
    from silkrein.schematic.authoring.sch_gd import ship_guard
    from silkrein.schematic.authoring.sch_gd.registry_rescue import _rung_gains_nothing_shipped

    orient = "connection_aware_orient"
    lex = {name: {"was": (0, 0, 4, 0), "now": (0, 0, 4, 0)}
           for name in ("shipped_diag_lex", "shipped_ink_lex", "shipped_prod_lex")}
    for name, table in lex.items():
        monkeypatch.setattr(ship_guard, name, lambda _spec, combo, table=table: table[combo])
    assert _rung_gains_nothing_shipped({}, "was", "now", orient)
    assert not _rung_gains_nothing_shipped({}, "was", "now", "interior_pin_labels")
    for parts, declined in ((("U1#u1", "U1#u2", "R1"), True), (("U1", "R1"), False)):   # #1173
        assert _rung_gains_nothing_shipped({}, "was", "now", "label_outward_justify",
                                           parts=parts) is declined
    for better in ((0, 0, 3, 9), None):
        lex["shipped_ink_lex"]["now"] = better
        assert not _rung_gains_nothing_shipped({}, "was", "now", orient)


def test_i2c_pullup_pair_keeps_its_sheet():
    """The orient rung no longer turns C1 for a sheet that scores the same, so the comb
    that put C1's value against the SDA wire is judged from the unturned sheet."""
    from silkrein.schematic.authoring.sch_gd.verification.golden import load_spec
    combo = run_on_spec(load_spec("i2c_pullup_pair")).lever_selection["combo"]
    assert "connection_aware_orient" not in combo
    assert "pin_pose" not in combo
