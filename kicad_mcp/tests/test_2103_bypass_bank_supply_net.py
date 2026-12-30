"""SR-2103: a bypass bank is a SUPPLY rail's decoupling — detection now asks for
positive evidence that the net is a supply.

SR-2099 (SR-2076) declined a net only when its anchoring pin was positively typed
as a signal (input/output/bidirectional/…). A signal pin typed ``passive`` or
``unspecified`` still passed, and on the routine corpus that was twelve banks:
soft-start caps (``SS``, ``SS1-3``, ``SS_TR``), a charger's constant-current
``CC``, lt3045's ``SET``, ``POR``, two ``AIN`` filter nodes and ``RF_OUT``.

Pin TYPE cannot be the fix, because 30 routine fixtures draw their IC with a
``Connector_Generic:Conn_01xNN`` stand-in whose every pin is ``passive``
``Pin_N``. What carries the evidence there is the NET name, and the rails on
those sheets are named for what they are: ``VIN_5V``, ``VDD_1V8``, ``V+``,
``BIAS``, ``LDOCAP``. The tests at the bottom pin that side: every real
decoupling bank the corpus had on a non-``is_power_net`` name is still one.
"""
from __future__ import annotations

import pytest

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch_gd.bypass_bank import _is_supply_name, detect_bypass_banks
from kicad_mcp.authoring.sch_gd.glue import _catalog_for
from kicad_mcp.authoring.sch_gd.verification import golden as gh
from tests._tps56a37_assets import tps56a37_symbol  # noqa: F401  (autouse)
from tests._tps61235_assets import tps61235_symbol  # noqa: F401  (autouse)

_C = {"symbol": "Device:C", "value": "100nF",
      "footprint": "Capacitor_SMD:C_0603_1608Metric"}
_STANDIN = {"symbol": "Connector_Generic:Conn_01x08", "value": "IC",
            "footprint": "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm"}


def _banks(spec: dict) -> set:
    circuit = parse_spec(spec, strict=False)
    catalog = _catalog_for(circuit, spec.get("_lib_symbols", {}))
    return {(b.supply_net, b.consumer_ref, b.cap_refs)
            for b in detect_bypass_banks(circuit, catalog)}


def _standin_scene(net: str) -> dict:
    """A stand-in IC (all pins ``passive``) with one cap to GND on ``net``."""
    return {
        "parts": [{"ref": "U1", **_STANDIN}, {"ref": "C1", **_C}],
        "nets": [
            {"name": net, "nodes": [["U1", "1"], ["C1", "1"]]},
            {"name": "GND", "nodes": [["U1", "4"], ["C1", "2"]]},
        ],
    }


@pytest.mark.parametrize("net", ["SS", "SS_TR", "CC", "SET", "POR", "AIN",
                                 "RF_OUT", "COMP", "VOUT_SENSE", "VIN+"])
def test_signal_net_on_a_passive_pin_is_not_a_bank(net):
    assert _banks(_standin_scene(net)) == set()


@pytest.mark.parametrize("net", ["+3V3", "VCC", "VIN_5V", "VDD_1V8", "V+",
                                 "V-", "BIAS", "LDOCAP", "VREF+", "DEC1",
                                 "AVCC", "REGN"])
def test_supply_net_on_a_passive_pin_is_still_a_bank(net):
    assert _banks(_standin_scene(net)) == {(net, "U1", ("C1",))}


def test_power_typed_pin_vouches_for_an_unnamed_net():
    """The pin, not the net, can carry the evidence: an LM358 ``V+``
    (``power_in``) on an auto-named net is still that op-amp's supply bank."""
    spec = {
        "parts": [{"ref": "U1", "symbol": "Amplifier_Operational:LM358",
                   "value": "LM358",
                   "footprint": "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm"},
                  {"ref": "C1", **_C}],
        "nets": [
            {"name": "Net-(C1-Pad1)", "nodes": [["U1", "8"], ["C1", "1"]]},
            {"name": "GND", "nodes": [["U1", "4"], ["C1", "2"]]},
        ],
    }
    assert _banks(spec) == {("Net-(C1-Pad1)", "U1", ("C1",))}


def test_bare_sign_is_not_a_supply_name():
    """An op-amp's ``+`` / ``-`` INPUT pin names must not read as rails."""
    assert not _is_supply_name("+") and not _is_supply_name("-")


def _corpus_nets(fx: str) -> set:
    try:
        spec = gh.load_spec(fx)
    except FileNotFoundError:
        pytest.skip("hand_authored_references corpus not available")
    return {net for (net, _c, _caps) in _banks(spec)}


# The twelve corpus banks SR-2103 removes — every one a signal net.
_LEFT = [("compensation_network", "AIN"), ("lt3045", "SET"),
         ("pi_filter", "RF_OUT"), ("por_rc", "POR"), ("rc_lowpass", "AIN"),
         ("tps56a37", "SS"), ("tps61088", "SS"), ("tps61235", "CC"),
         ("tps65263", "SS1"), ("tps65263", "SS2"), ("tps65263", "SS3"),
         ("tps7h4012", "SS_TR")]

# Every corpus bank on a net ``is_power_net`` does not name — the cases a bare
# "power nets only" rule would have dropped (SR-2099's measurement). All stay.
_KEPT = [("dual_ldo_power_tree", "VIN_5V"), ("dual_ldo_power_tree", "VDD_1V8"),
         ("lt8640", "BIAS"), ("lt8640s", "BIAS"), ("tps7h4012", "LDOCAP"),
         ("mcu_dec_bank", "DEC1"), ("mcu_dec_bank", "DEC4"),
         ("mcu_vcap", "VCAP1"), ("mcu_vcap", "VCAP2"),
         ("opamp_inverter", "V+"), ("opamp_inverter", "V-"),
         ("opamp_buffer", "V+"), ("opamp_buffer", "V-"),
         ("vref_caps", "VREF+")]


@pytest.mark.parametrize("fx,net", _LEFT)
def test_corpus_signal_bank_is_gone(fx, net):
    assert net not in _corpus_nets(fx)


@pytest.mark.parametrize("fx,net", _KEPT)
def test_corpus_rail_bank_off_the_power_vocabulary_stays(fx, net):
    assert net in _corpus_nets(fx)
