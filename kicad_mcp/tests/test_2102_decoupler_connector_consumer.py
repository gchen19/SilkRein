"""SR-2102: the pin-count fallback never names a connector as a cap's consumer.

``decoupler_snap._resolve_consumer`` is what the Layer-2 ``decoupler`` snap, the
legacy snap, the orientation passes and the comb/anchor helpers ask "which chip
does this cap bypass?". It picked the highest-pin-count peer on any shared
non-GND net and had no connector test, so on the SR-2075 13-part repro (an ISP
header J2 whose pin 2 is the only multi-pin pin on +5V) it answered J2 for C3,
C4 and C7 — and the snap seated C7 on J2's MOSI port label (HARD
``label_inside_body``). SR-2075 had already taught ``bypass_bank`` the same
lesson; this reuses its ``_is_connector`` (J ref or ``role == "connector"``,
never the symbol library).

With no other candidate the cap has no consumer (None) and keeps its solved
position. The SUBSYSTEM tier never declines a connector: one the author
grouped with the cap is still a mate (SR-2326 only ranks it after an IC-like
mate). Declining it there was measured and rejected — usb_front_end_c's
selection moved to a combo that draws C1/C2 upside down (a blind Opus judge
preferred main in both orders) and usb_front_end_micro's VBUS cap fell between
J1's port labels. The tests at the bottom pin the other side:
a real IC on the same rail is still found, and a stand-in IC drawn with a
``Connector_Generic`` symbol is still a consumer.
"""
from __future__ import annotations

import pytest

from kicad_mcp.authoring.pcb.spec_model import layout_group_of
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch.placement.decoupler_snap import _pin_count_per_ref, _resolve_consumer
from kicad_mcp.authoring.sch_gd.verification import golden as gh

_C = {"symbol": "Device:C", "value": "100nF",
      "footprint": "Capacitor_SMD:C_0603_1608Metric"}
_R = {"symbol": "Device:R", "value": "10k",
      "footprint": "Resistor_SMD:R_0603_1608Metric"}
_HDR = {"symbol": "Connector_Generic:Conn_02x03_Odd_Even", "value": "ISP",
        "footprint": "Connector_PinHeader_2.54mm:PinHeader_2x03_P2.54mm_Vertical"}
_MCU = {"symbol": "MCU_Microchip_ATmega:ATmega328P-A", "value": "ATmega328P-A",
        "footprint": "Package_QFP:TQFP-32_7x7mm_P0.8mm"}


def _scene(ref: str = "J2", *, with_mcu: bool = False, **extra) -> dict:
    """The SR-2075 sheet's +5V corner: a 2x3 header whose pin 2 sits on +5V with
    three decoupling caps and a pull-up — optionally plus an MCU on +5V."""
    parts = [{"ref": ref, **_HDR, **extra}, {"ref": "R14", **_R},
             {"ref": "C3", **_C}, {"ref": "C4", **_C}, {"ref": "C7", **_C}]
    vcc = [["C3", "1"], ["C4", "1"], ["C7", "1"], ["R14", "1"], [ref, "2"]]
    gnd = [["C3", "2"], ["C4", "2"], ["C7", "2"], [ref, "6"]]
    if with_mcu:
        parts.append({"ref": "U1", **_MCU})
        vcc.append(["U1", "4"])
        gnd.append(["U1", "3"])
    return {"parts": parts, "nets": [
        {"name": "+5V", "nodes": vcc}, {"name": "GND", "nodes": gnd},
        {"name": "RESET", "nodes": [[ref, "5"]]},
        {"name": "MOSI", "nodes": [[ref, "4"]]},
        {"name": "MISO", "nodes": [[ref, "1"]]},
        {"name": "SCK", "nodes": [[ref, "3"]]},
        {"name": "RXD", "nodes": [["R14", "2"]]},
    ] + ([{"name": "PD0", "nodes": [["U1", "30"]]},
          {"name": "PD1", "nodes": [["U1", "31"]]}] if with_mcu else [])}


def _consumers(spec: dict, refs=("C3", "C4", "C7")) -> dict:
    c = parse_spec(spec, strict=False)
    pc = _pin_count_per_ref(c.nets)
    pbr = {p.ref: p for p in c.parts}
    return {(r, prefer): _resolve_consumer(r, layout_group_of(pbr[r]), c.nets, pc,
                                           pbr, prefer_ic=prefer, stable_order=True)
            for r in refs for prefer in (False, True)}


@pytest.mark.parametrize("ref,extra", [
    ("J2", {}),                          # J ref
    ("P2", {"role": "connector"}),       # explicit role, non-J ref
])
def test_connector_alone_on_the_rail_is_no_consumer(ref, extra):
    got = _consumers(_scene(ref, **extra))
    assert set(got.values()) == {None}, got


def test_a_connector_subsystem_mate_is_still_a_mate():
    """The subsystem tier is author intent and is left as it was: a connector
    grouped with the cap (an input bulk cap at the jack) is still its consumer."""
    spec = _scene()
    for p in spec["parts"]:
        if p["ref"] in ("J2", "C7"):
            p["subsystem"] = "isp"
    got = _consumers(spec, refs=("C7",))
    assert set(got.values()) == {"J2"}, got


def test_an_ic_on_the_same_rail_is_still_the_consumer():
    got = _consumers(_scene(with_mcu=True))
    assert set(got.values()) == {"U1"}, got


def test_ic_drawn_with_a_connector_library_symbol_is_still_a_consumer():
    """30 routine fixtures draw their IC with a ``Connector_Generic`` stand-in
    (ref ``U1``): the symbol library must not decide."""
    got = _consumers(_scene("U9"))
    assert set(got.values()) == {"U9"}, got


@pytest.mark.parametrize("fx,cap,want", [
    # C1 on +VDC bypasses the charger, U3.18, not the USB-C jack J1. Until #571 the
    # fixtures had U3.18 on a net of its own, so this row read None.
    ("solar_charger_pd", "C1", "U3"),
    ("solar_charger_full", "C1", "U3"),
    # Subsystem-mates: a jack that is the only mate stays the pick.
    ("usb_front_end_micro", "C2", "J1"),
    # SR-2326: a jack yields to an IC-like subsystem-mate — C2 bypasses the ESD
    # chip U2, not J1 (the snap used to stack six VBUS labels on J1's column).
    ("usb_front_end_c", "C2", "U2"),
])
def test_corpus_consumers(fx, cap, want):
    got = _consumers(gh.load_spec(fx), refs=(cap,))
    assert set(got.values()) == {want}, got
