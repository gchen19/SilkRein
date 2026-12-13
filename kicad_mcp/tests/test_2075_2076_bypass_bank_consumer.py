"""SR-2075 / SR-2076: what counts as a bypass bank's consumer, and its supply pin.

``detect_bypass_banks`` was pure netlist shape — one >=3-pin part's pin plus a
cap to GND. Two things have that shape and are not a bank.

SR-2075 — a CONNECTOR. On a 13-part subset of rs485_node the ISP header's pin 2
was the only multi-pin pin on ``+5V``, so ``bypass_rail`` anchored the three
+5V decoupling caps on the header and claimed the net. The motif's own wires
left the header cleanly; the net's OTHER members (a pull-up and a ferrite the
motif does not draw) were then joined by the stray-pin connectivity repair,
which does not treat a multi-pin member's body as an obstacle and ran the wire
through the header: ``wire_through_body`` plus two ``wire_over_pin_stub``, all
LETHAL, through the real ``build_project``. The four-part scene below is that
sheet delta-minimised.

SR-2076 — a SIGNAL pin. A reset RC, an ADC anti-alias filter and a Sallen-Key
shunt cap are all "one IC pin, one cap to GND". SR-2074 guarded the one instance
that shipped a dangling spur (``_filter_caps``); the detector still called
every such net a bank.

Both declines act on positive evidence only, and the tests at the bottom pin
the other side: a stand-in IC symbol from the ``Connector_Generic`` library and
a decoupling pin the symbol happens to type ``input`` are still banks.
"""
from __future__ import annotations

import warnings

import pytest

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch_gd.bypass_bank import detect_bypass_banks
from kicad_mcp.authoring.sch_gd.glue import _catalog_for, _run_once
from kicad_mcp.authoring.sch_gd.verification import golden as gh

_C = {"symbol": "Device:C", "value": "100nF",
      "footprint": "Capacitor_SMD:C_0603_1608Metric"}
_R = {"symbol": "Device:R", "value": "10k",
      "footprint": "Resistor_SMD:R_0603_1608Metric"}
_HDR = {"symbol": "Connector_Generic:Conn_02x03_Odd_Even", "value": "ISP",
        "footprint": "Connector_PinHeader_2.54mm:PinHeader_2x03_P2.54mm_Vertical"}
_MCU = {"symbol": "MCU_Microchip_ATmega:ATmega328P-A", "value": "ATmega328P-A",
        "footprint": "Package_QFP:TQFP-32_7x7mm_P0.8mm"}
_OPAMP = {"symbol": "Amplifier_Operational:LM358", "value": "LM358",
          "footprint": "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm"}


def _header_scene(ref: str = "J2", **extra) -> dict:
    """The SR-2075 sheet, delta-minimised: a 2x3 header whose pin 2 is the only
    multi-pin pin on +5V, two +5V decoupling caps, and one more +5V member
    (R14) that the motif does not draw."""
    return {
        "parts": [
            {"ref": ref, **_HDR, **extra},
            {"ref": "R14", **_R},
            {"ref": "C3", **_C},
            {"ref": "C4", **_C},
        ],
        "nets": [
            {"name": "+5V", "nodes": [["C3", "1"], ["C4", "1"], ["R14", "1"],
                                      [ref, "2"]]},
            {"name": "GND", "nodes": [["C3", "2"], ["C4", "2"], [ref, "6"]]},
            {"name": "RESET", "nodes": [[ref, "5"]]},
            {"name": "MOSI", "nodes": [[ref, "4"]]},
            {"name": "MISO", "nodes": [[ref, "1"]]},
            {"name": "SCK", "nodes": [[ref, "3"]]},
            {"name": "RXD", "nodes": [["R14", "2"]]},
        ],
    }


def _banks(spec: dict) -> set:
    circuit = parse_spec(spec, strict=False)
    catalog = _catalog_for(circuit, spec.get("_lib_symbols", {}))
    return {(b.supply_net, b.consumer_ref, b.cap_refs)
            for b in detect_bypass_banks(circuit, catalog)}


def _run(spec: dict):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return _run_once(spec)


def _wires_through(res, ref: str) -> list:
    """Wires with a segment strictly inside ``ref``'s body box."""
    x0, y0, x1, y1 = res.ref_bboxes[ref]
    out = []
    for w in res.geometry.wires:
        lo_x, hi_x = sorted((w.a[0], w.b[0]))
        lo_y, hi_y = sorted((w.a[1], w.b[1]))
        if (lo_x < x1 - 0.01 and hi_x > x0 + 0.01
                and lo_y < y1 - 0.01 and hi_y > y0 + 0.01):
            out.append((w.net, w.a, w.b))
    return out


# --------------------------------------------------------------------------
# SR-2075 — a connector is not a consumer
# --------------------------------------------------------------------------

@pytest.mark.parametrize("ref,extra", [
    ("J2", {"role": "connector"}),     # the reported sheet
    ("J2", {}),                        # the ref alone says it
    ("P1", {"role": "connector"}),     # the role alone says it
])
def test_connector_is_not_a_bank_consumer(ref, extra):
    assert _banks(_header_scene(ref, **extra)) == set()


def test_no_bank_row_is_anchored_on_the_header_and_no_wire_crosses_it():
    res = _run(_header_scene("J2", role="connector"))
    rows = [e for e in res.layer2["engaged"] if e["template"] == "bypass_rail"]
    assert rows == [], rows
    assert _wires_through(res, "J2") == []


def test_ic_pin_plus_header_pin_does_not_become_a_bank():
    """Declining a connector must not be done by ignoring its pin: a rail on
    one IC pin AND a header pin was never a bank (two multi-pin pins), and
    dropping the header from the count would invent one."""
    spec = {
        "parts": [{"ref": "U1", **_MCU}, {"ref": "J2", **_HDR},
                  {"ref": "C3", **_C}, {"ref": "C4", **_C}],
        "nets": [
            {"name": "AVCC", "nodes": [["U1", "18"], ["J2", "2"],
                                       ["C3", "1"], ["C4", "1"]]},
            {"name": "GND", "nodes": [["U1", "3"], ["J2", "6"],
                                      ["C3", "2"], ["C4", "2"]]},
        ],
    }
    assert _banks(spec) == set()


def test_ic_drawn_with_a_connector_library_symbol_is_still_a_consumer():
    """30 routine fixtures draw their IC as ``Connector_Generic:Conn_01xNN``
    with ref ``U1``. The symbol library says nothing about the part class."""
    spec = _header_scene("U1")
    assert _banks(spec) == {("+5V", "U1", ("C3", "C4"))}


# --------------------------------------------------------------------------
# SR-2076 — a signal pin is not a supply pin
# --------------------------------------------------------------------------

def test_adc_filter_node_is_not_a_bank():
    """rs485_node's two ADC inputs (PC0/PC1, typed ``bidirectional``). Asserted
    on the DETECTOR, so it does not lean on ``bypass_rail``'s ``_filter_caps``
    guard — AIN1_F has no series R here and that guard never saw it."""
    spec = {
        "parts": [{"ref": "U1", **_MCU}, {"ref": "R12", **_R},
                  {"ref": "C13", **_C}, {"ref": "C14", **_C}],
        "nets": [
            {"name": "+5V", "nodes": [["U1", "4"], ["U1", "6"]]},
            {"name": "GND", "nodes": [["U1", "3"], ["U1", "5"], ["U1", "21"],
                                      ["C13", "2"], ["C14", "2"]]},
            {"name": "AIN0", "nodes": [["R12", "1"]]},
            {"name": "AIN0_F", "nodes": [["R12", "2"], ["C13", "1"], ["U1", "23"]]},
            {"name": "AIN1_F", "nodes": [["C14", "1"], ["U1", "24"]]},
        ],
    }
    assert _banks(spec) == set()


def test_opamp_input_is_not_a_bank_and_its_supply_pins_are():
    """LM358: ``+`` (pin 3, ``input``) with a shunt cap is a filter node; ``V+``
    / ``V-`` (``power_in``) with a cap each are the supply banks — neither net
    name is in the rail vocabulary, the pin type is what vouches for them. The
    bare ``+`` pin name must not read as a signed rail spelling."""
    spec = {
        "parts": [{"ref": "U1", **_OPAMP}, {"ref": "C2", **_C},
                  {"ref": "Cvp", **_C}, {"ref": "Cvn", **_C}],
        "nets": [
            {"name": "PINP", "nodes": [["U1", "3"], ["C2", "1"]]},
            {"name": "V+", "nodes": [["U1", "8"], ["Cvp", "1"]]},
            {"name": "V-", "nodes": [["U1", "4"], ["Cvn", "1"]]},
            {"name": "GND", "nodes": [["C2", "2"], ["Cvp", "2"], ["Cvn", "2"]]},
        ],
    }
    assert _banks(spec) == {("V+", "U1", ("Cvp",)), ("V-", "U1", ("Cvn",))}


def _corpus_banks(fx: str) -> set:
    try:
        spec = gh.load_spec(fx)
    except FileNotFoundError:
        pytest.skip("hand_authored_references corpus not available")
    return _banks(spec)


@pytest.mark.parametrize("fx", ["mcu_reset_button", "mcu_reset_cap_only",
                                "mcu_reset_pullup"])
def test_reset_rc_cap_is_not_a_bank(fx):
    """NRST is typed ``input``; its shunt cap is the reset RC, not decoupling."""
    assert "NRST" not in {net for (net, _c, _caps) in _corpus_banks(fx)}


def test_decoupling_pin_typed_input_is_still_a_bank():
    """``mcu_dec_bank`` types DEC1 ``input``. The pin's NAME carries the
    internal-regulator role, and that outranks the electrical type."""
    assert {net for (net, _c, _caps) in _corpus_banks("mcu_dec_bank")} \
        == {"DEC1", "DEC2", "DEC3", "DEC4"}


def test_rail_named_net_on_an_output_pin_is_still_a_bank():
    """``series_vref``: the reference's OUT pin is typed ``output`` and drives
    ``VOUT``. The net name is a rail name, so its output cap stays a bank."""
    assert "VOUT" in {net for (net, _c, _caps) in _corpus_banks("series_vref")}
