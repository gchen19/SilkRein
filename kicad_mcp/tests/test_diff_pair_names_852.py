"""#852: one recogniser of differential pairs, and every caller asks it.

The table is the issue's twenty spellings and the ones that ``main`` paired before. It is read
one pair at a time and, more to the point, all at once: a rule that boils ``LVDS_TX_P`` and
``LVDS_RX_P`` down to the same key passes the first test and loses a pair on a real board.
"""
from __future__ import annotations

import importlib
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from silkrein.analysis.analysis.graph import NetGraph
from silkrein.analysis.analysis.impedance import find_diff_pairs as impedance_pairs
from silkrein.analysis.analysis.layout_rules_derive import _looks_like_usb, derive_layout_rules
from silkrein.core.analysis import length_match
from silkrein.core.authoring.diff_pair_coupling import class_pairs
from silkrein.core.diff_pair_names import (
    find_diff_pairs,
    half_pairs,
    no_pair_reason,
    unsure_pairs,
)
from silkrein.parts.symbols import banking
from silkrein.server import design_review_rows

#: The package has a function of this name in front of the module.
annotate = importlib.import_module("silkrein.analysis.analysis.annotate")
ROOT = Path(__file__).resolve().parents[2]
USB_UART = "evals/fixtures/planted_defects/connector_constrained/project/usb_uart.kicad_pcb"
RS485_NODE = ("experiments/authoring_ab_1792/runs_r5_example/"
              "rs485_node/E_opus/rs485_node.kicad_pcb")

PAIRS = [
    # the issue's
    ("USB_DP", "USB_DN"), ("DP", "DN"), ("ETH_TXP", "ETH_TXN"), ("TX0+", "TX0-"),
    ("HDMI_D0+", "HDMI_D0-"), ("CANH", "CANL"), ("CAN_H", "CAN_L"),
    ("LVDS_CLKP", "LVDS_CLKN"), ("RS485_A", "RS485_B"), ("PCIE_TX_DP", "PCIE_TX_DN"),
    ("USB_DP_CONN", "USB_DN_CONN"), ("CLK_POS", "CLK_NEG"), ("Clk_Pos", "Clk_Neg"),
    ("/USB_DP", "/USB_DN"), ("/Backplane/D+", "/Backplane/D-"),
    # paired before
    ("USB2_DP", "USB2_DM"), ("USB2_DP_R", "USB2_DM_R"), ("USB2_DP_CONN", "USB2_DM_CONN"),
    ("USB_D+", "USB_D-"), ("LVDS_TX_P", "LVDS_TX_N"), ("LVDS_RX_P", "LVDS_RX_N"),
    ("TX_P_C", "TX_N_C"), ("Net-(U6-DP1)", "Net-(U6-DM1)"), ("Net-(J1-D+)", "Net-(J1-D-)"),
    ("/MCU_D_P", "/MCU_D_N"),
    # their neighbours: the other lane, the other direction, the other sheet, lower case
    ("ETH_RXP", "ETH_RXN"), ("TX1+", "TX1-"), ("HDMI_D1+", "HDMI_D1-"),
    ("MIPI_D0P", "MIPI_D0N"), ("MIPI_D1P", "MIPI_D1N"), ("FDCAN1_H", "FDCAN1_L"),
    ("/io/CANH", "/io/CANL"), ("RXp", "RXn"), ("usb_dp", "usb_dm"),
    ("RS485_1_A", "RS485_1_B"), ("MDI[0]+", "MDI[0]-"),
    # what USB parts call their data lines, a CH340's under KiCad's own net name
    ("Net-(U1-UD+)", "Net-(U1-UD-)"), ("DD+", "DD-"), ("USBD+", "USBD-"), ("HSD+", "HSD-"),
    ("1D+", "1D-"), ("HHSDPA", "HHSDMA"), ("DPU", "DMU"),
    ("Net-(U1-PGA0_DP{slash}ADC0_DP0)", "Net-(U1-PGA0_DM{slash}ADC0_DM0)"),
    ("TDP", "TDN"), ("SFP_RDP", "SFP_RDN"), ("USB_DPR", "USB_DMR"), ("RS485_DP", "RS485_DN"),
]
NOT_PAIRS = [
    ("MOSI", "MISO"), ("EN_P", "EN_N"), ("U1_EN_P", "U1_EN_N"), ("BUS_A", "BUS_B"),
    ("LVDS_TX_P", "LVDS_RX_N"), ("USB_DP", "USB_DN_CONN"), ("/a/USB_DP", "/b/USB_DN"),
    ("LED+", "LED-"), ("LOAD+", "LOAD-"), ("VDD+", "VDD-"), ("VREFSD+", "VREFSD-"),
    ("BAT+", "BAT-"), ("C1+", "C1-"), ("+12", "-12"), ("VPOS", "VNEG"), ("VDDP", "VDDN"),
    ("GATE_H", "GATE_L"), ("SCAN_H", "SCAN_L"), ("VIP", "VIN"), ("DPA", "DMA"),
    ("IO1_P2", "IO1_N2"),
]


@pytest.mark.parametrize(("pos", "neg"), PAIRS)
def test_a_spelling_is_a_pair_positive_leg_first(pos, neg):
    assert find_diff_pairs([neg, "GND", pos]) == [(pos, neg)]


@pytest.mark.parametrize("sheet", ["", "/", "/io/"])
@pytest.mark.parametrize(("a", "b"), NOT_PAIRS)
def test_names_that_must_not_pair(a, b, sheet):
    """KiCad writes the sheet in front of a local label's name: ``/IO1_P2``."""
    assert find_diff_pairs([sheet + a, sheet + b]) == []


@pytest.mark.parametrize("sheet", ["/", "/USB_DEBUG/", "/en_/"])
def test_the_sheet_changes_no_pair(sheet):
    assert find_diff_pairs([sheet + n for pair in PAIRS for n in pair]) == sorted(
        (sheet + p, sheet + n) for p, n in PAIRS)


def test_all_of_them_on_one_board():
    names = [n for pair in PAIRS for n in pair] + ["GND", "BAT+", "BAT-", "GATE_H", "GATE_L"]
    assert find_diff_pairs(names) == sorted(PAIRS)
    assert find_diff_pairs(reversed(names)) == sorted(PAIRS)


# --- KiCad's own names, with the pad behind a pin name that a part has twice (#1047) ---

J1_PAIR = ("Net-(J1-D+-PadA6)", "Net-(J1-D--PadA7)")


@pytest.mark.parametrize(("pos", "neg"), [
    J1_PAIR,
    ("Net-(J1-DP1-PadA6)", "Net-(J1-DN1-PadB7)"),
    ("Net-(J1-DP-PadB6)", "Net-(J1-DM-PadA7)"),
    ("Net-(U3-TX0+-Pad12)", "Net-(U3-TX0--Pad3)"),
    ("Net-(U2-CANH-Pad7)", "Net-(U2-CANL-Pad6)"),
])
def test_auto_names_pair_by_pin_name_whatever_the_pad(pos, neg):
    assert find_diff_pairs([neg, "GND", pos]) == [(pos, neg)]
    assert half_pairs([neg, pos]) == []


@pytest.mark.parametrize(("a", "b"), [
    ("Net-(J1-D+-PadA6)", "Net-(J2-D--PadA7)"),
    ("Net-(J1-D+-PadA6)", "Net-(J2-D--PadA6)"),
    ("Net-(J1-TX1+-PadA2)", "Net-(J1-TX2--PadB3)"),         # another lane
    ("Net-(J1-TX1+-PadA2)", "Net-(J1-RX1--PadB10)"),
    ("Net-(BT1-+-Pad1)", "Net-(BT1---Pad2)"),
    ("Net-(U1-C1+-Pad1)", "Net-(U1-C1--Pad3)"),
    ("Net-(U1-GATE_H-Pad1)", "Net-(U1-GATE_L-Pad3)"),
    ("Net-(J1-PadA6)", "Net-(J1-PadA7)"),
    # the leg is read off the pin, never off the reference
    ("Net-(DP1-A-Pad1)", "Net-(DN1-A-Pad1)"),
    ("Net-(DP1-A-Pad1)", "Net-(DN1-A-Pad2)"),
    ("Net-(TXP-K)", "Net-(TXN-K)"),
])
def test_auto_names_that_must_not_pair(a, b):
    assert find_diff_pairs([a, b]) == []


def test_two_connectors_keep_their_own_pairs():
    legs = [f"Net-(J{n}-D{leg})" for n in (1, 2) for leg in ("+-PadA6", "--PadA7")]
    assert find_diff_pairs(legs) == [(legs[0], legs[1]), (legs[2], legs[3])]


def test_a_pin_name_on_several_nets_pairs_by_the_row_of_the_receptacle_or_not_at_all():
    rows = ["Net-(J1-D+-PadA6)", "Net-(J1-D--PadA7)", "Net-(J1-D+-PadB6)", "Net-(J1-D--PadB7)"]
    assert find_diff_pairs(rows) == [(rows[0], rows[1]), (rows[2], rows[3])]
    assert find_diff_pairs(rows[:3]) == [(rows[0], rows[1])]
    assert half_pairs(rows[:3]) == [rows[2]]
    two_ports = ["Net-(J1-D+-Pad3)", "Net-(J1-D--Pad2)", "Net-(J1-D+-Pad7)", "Net-(J1-D--Pad6)"]
    assert find_diff_pairs(two_ports) == []                 # which goes with which is a guess
    assert half_pairs(two_ports) == sorted(two_ports)


def test_the_usb_pair_of_solar_charger_is_compared_and_no_lone_half():
    res = _match(ROOT / "solar_charger/solar_charger.kicad_pcb")
    assert "/".join(J1_PAIR) in [g["group"] for g in res["groups"]]
    assert not [r for r in res["not_checked"] if r.get("net") in J1_PAIR]


def _annotated(names: list[str]) -> set[tuple[str, str]]:
    graph = NetGraph.from_describe({"components": [], "nets": [
        {"code": str(i), "name": n, "nodes": []} for i, n in enumerate(names)]})
    annotate.annotate(graph)
    return {(n, t.diff_partner) for n, t in graph.net_tags.items() if t.diff_partner}


def test_every_caller_gives_the_same_answer():
    names = sorted({n for pair in PAIRS + NOT_PAIRS for n in pair})
    want = find_diff_pairs(names)
    assert set(PAIRS) <= set(want)
    assert length_match.find_diff_pairs is impedance_pairs is find_diff_pairs
    assert _annotated(names) == {leg for p, n in want for leg in ((p, n), (n, p))}
    assert class_pairs(names)[0][:len(want)] == want


def test_the_copies_are_gone():
    """A second table of polarity tokens is how two parts of the product came to disagree."""
    for module, name in ((annotate, "_POLARITY_SUBS"), (length_match, "_POLARITY_SUBS"),
                         (banking, "_DIFF_PAIR_RE"), (banking, "diff_pair_key")):
        assert not hasattr(module, name), f"{module.__name__}.{name}"


@pytest.mark.parametrize(("board", "pairs"), [
    ("solar_charger/solar_charger.kicad_pcb", [
        ("Net-(J1-D+-PadA6)", "Net-(J1-D--PadA7)"), ("Net-(U6-DP1)", "Net-(U6-DM1)")]),
    (USB_UART, [("USB_DP", "USB_DN")]),
    (RS485_NODE, [("RS485_A", "RS485_B")]),
])
def test_the_pairs_of_three_boards(board, pairs):
    text = (ROOT / board).read_text(encoding="utf-8")
    assert find_diff_pairs(re.findall(r'\(net (?:\d+ )?"([^"]+)"\)', text)) == pairs


def test_a_lone_leg_is_named_and_an_active_low_line_is_not():
    assert half_pairs(["CANH", "USB_DP", "LVDS_TX_N", "TX0+", "RS485_A", "D-"]) == [
        "CANH", "D-", "LVDS_TX_N", "RS485_A", "TX0+", "USB_DP"]
    assert half_pairs(["INT_N", "RESET_N", "SHDN", "PWDN", "VDDP", "TX", "CLK", "GATE_L", "+3V3",
                       "D1", "unconnected-(U1-DP-Pad3)", "USB_DP", "USB_DM"]) == []


def test_the_reason_names_what_was_passed_over():
    assert no_pair_reason(["GND", "+3V3"]) == "no differential pair recognised"
    why = no_pair_reason(["CANH", "BAT+", "BAT-"])
    assert "one half: CANH" in why and "Not taken for a pair: BAT+ / BAT-" in why
    assert unsure_pairs(["BAT+", "BAT-", "USB_D+", "USB_D-", "VPOS", "VNEG"]) == [
        ("BAT+", "BAT-"), ("VPOS", "VNEG")]


@pytest.mark.parametrize(("pos", "neg", "usb"), [
    ("USB_DP", "USB_DN", True), ("USB_D+", "USB_D-", True), ("DP", "DM", True),
    ("Net-(U6-DP1)", "Net-(U6-DM1)", True), ("PCIE_TX_DP", "PCIE_TX_DN", False),
    ("DP", "DN", True), ("Net-(J1-D+-PadA6)", "Net-(J1-D--PadA7)", True),
    ("DP1.TX0+", "DP1.TX0-", False), ("DPHY0.D0_P", "DPHY0.D0_N", False),
    ("USB_D_P", "USB_D_N", True), ("/USB_C/DP", "/USB_C/DN", True),
    ("/USB_DEBUG/CANH", "/USB_DEBUG/CANL", False), ("/USB_C/DP1.TX0+", "/USB_C/DP1.TX0-", False),
    ("/PCIE/TX_DP", "/PCIE/TX_DN", False), ("Net-(U1-UD+)", "Net-(U1-UD-)", True),
    ("USBDP", "USBDM", True), ("USB_DATA0+", "USB_DATA0-", True), ("USB2_HSD+", "USB2_HSD-", True),
    # the D of an Ethernet or SFP pair's TD and RD, 100 ohm
    ("TDP", "TDN", False), ("RD+", "RD-", False), ("SFP_TDP", "SFP_TDN", False),
    ("TXDP", "TXDN", False), ("TX_DP", "TX_DN", False),
    ("CAM1_DP0", "CAM1_DN0", False),
    # DP / DN is anybody's spelling; DP / DM and D+ / D- are USB's
    ("RS485_DP", "RS485_DN", False), ("REFCLK_DP", "REFCLK_DN", False),
    ("LANE0_DP", "LANE0_DN", False), ("TX0_DP", "TX0_DN", False), ("SENSOR_DP", "SENSOR_DN", False),
    ("Net-(U6-DP1)", "Net-(U6-DN1)", True), ("/USB_C/HUB_DP", "/USB_C/HUB_DN", True),
    ("MCU_DP", "MCU_DM", True), ("MCU_D+", "MCU_D-", True), ("RS485_D+", "RS485_D-", False),
    ("USB_DPR", "USB_DMR", True), ("USB_D_CONN_P", "USB_D_CONN_N", True),
    ("USB_D_R_P", "USB_D_R_N", True), ("USB_D_TX_P", "USB_D_TX_N", False),
    ("USB_D1_CONN_P", "USB_D1_CONN_N", True), ("USB_D_ESD_CONN_P", "USB_D_ESD_CONN_N", True),
    ("USB_DIFF_P", "USB_DIFF_N", True), ("USB_DN1_P", "USB_DN1_N", True),
    ("USB_D1_CONN+", "USB_D1_CONN-", True), ("USB_D1_SSTX_P", "USB_D1_SSTX_N", False),
    ("HHSDPA", "HHSDMA", True), ("DPU", "DMU", True),
    ("USB_UD+", "USB_UD-", True), ("USB_UDP", "USB_UDM", True),
    ("Net-(USB1-UD+)", "Net-(USB1-UD-)", True),
    ("USB_DP1_TX_P", "USB_DP1_TX_N", False), ("USB_DEBUG_CANH", "USB_DEBUG_CANL", False),
    ("ETH_TRD+", "ETH_TRD-", False), ("LVDS_TX_P", "LVDS_TX_N", False),
    ("CANH", "CANL", False),
    # a sheet whose name holds LANE (as in Plane) is not that interface; a lane name with a
    # prefix, or a clock or Ethernet name holding CLK / ETH, still is (#984)
    ("/Backplane/D+", "/Backplane/D-", True), ("Clk_Pos", "Clk_Neg", False),
    ("REFCLK_D+", "REFCLK_D-", False), ("REFCLK_DP", "REFCLK_DM", False),
    ("SYSCLK_D+", "SYSCLK_D-", False), ("GETH_D+", "GETH_D-", False),
    ("SERDESLANE0_D+", "SERDESLANE0_D-", False), ("PHY0LANE1_D+", "PHY0LANE1_D-", False),
    ("QSFPLANE0_D+", "QSFPLANE0_D-", False), ("EDPLANE0_D+", "EDPLANE0_D-", False)])
def test_a_pcie_pair_does_not_get_the_usb_impedance(pos, neg, usb):
    """``PCIE_TX_DP`` has a ``DP`` in it; now that it pairs, it must not get USB's 90 ohm."""
    assert _looks_like_usb(pos, neg) is usb


@pytest.mark.parametrize(("a", "b", "far", "classes"), [
    ("USB_DP", "USB_DM", ("Net-(U1-PA12{slash}USB_DP)", "Net-(U1-PA11{slash}USB_DM)"),
     ("DiffPair_USB", "DiffPair_USB")),
    ("ETH_TXP", "ETH_TXN", ("Net-(U1-PA12{slash}ETH_TXP)", "Net-(U1-PA11{slash}ETH_TXN)"),
     ("DiffPair", "DiffPair")),
    # an LPC11U24's pull-up switch and an amplifier's output: the resistor is no series one
    ("USB_DP", "USB_DM", ("USB_CONN", "OA"), ("DiffPair", "DiffPair"))])
def test_a_line_keeps_its_class_behind_a_series_resistor(a, b, far, classes):
    """The MCU's side is named after two different pins, so it is no pair by name."""
    nets = {a: ("J1", "R1"), far[0]: ("R1", "U1"), b: ("J1", "R2"), far[1]: ("R2", "U1")}
    graph = NetGraph.from_describe({
        "components": [{"ref": ref} for ref in ("J1", "R1", "R2", "U1")],
        "nets": [{"code": str(i), "name": net, "nodes": [
            {"ref": ref, "pin": str(i), "pintype": "passive"} for ref in refs]}
            for i, (net, refs) in enumerate(nets.items(), 1)]})
    assert find_diff_pairs(far) == []
    annotate.annotate(graph)
    given = {x.pattern: x.netclass for x in derive_layout_rules(graph).assignments}
    near = "DiffPair_USB" if a == "USB_DP" else "DiffPair"
    assert (given[a], given[b], *(given[n] for n in far)) == (near, near, *classes)


@pytest.mark.parametrize(("far", "cls"), [
    (("Net-(U1-PA12{slash}USB_DP)", "Net-(U1-PA11{slash}USB_DM)"), "DiffPair_USB"),
    (("Net-(U1-PA10{slash}D+)", "Net-(U1-PA9{slash}D-)"), "DiffPair_USB"),
    (("Net-(U1-PA12{slash}ETH_DP)", "Net-(U1-PA11{slash}ETH_DM)"), "DiffPair"),
    (("Net-(U1-PA12)", "Net-(U1-PA11)"), "DiffPair")])
def test_a_pair_the_connector_shows_is_usb_by_its_own_names(far, cls):
    """Wired straight to the receptacle: J1's pins make the pair, the names do not."""
    graph = NetGraph.from_describe({
        "components": [{"ref": "J1"}, {"ref": "U1"}],
        "nets": [{"code": str(i), "name": net, "nodes": [
            {"ref": "J1", "pin": str(i), "pinfunction": pin, "pintype": "passive"},
            {"ref": "U1", "pin": str(i), "pinfunction": pin, "pintype": "passive"}]}
            for i, (net, pin) in enumerate(zip(far, ("D+", "D-"), strict=True), 1)]})
    annotate.annotate(graph)
    given = {x.pattern: x.netclass for x in derive_layout_rules(graph).assignments}
    assert [given[n] for n in far] == [cls, cls]


# --- a lone half beside a recognised pair (#982) -------------------------------------

def _renamed(tmp_path: Path, **nets: str) -> Path:
    """The fixture with nets renamed: ``USB_DP`` / ``USB_DN`` stay its one routed pair."""
    text = (ROOT / USB_UART).read_text(encoding="utf-8")
    for old, new in nets.items():
        assert f'"{old}"' in text
        text = text.replace(f'"{old}"', f'"{new}"')
    pcb = tmp_path / "usb_uart.kicad_pcb"
    pcb.write_text(text, encoding="utf-8")
    return pcb


def _match(pcb: Path, groups=None, tolerance_mm: float = 1.0) -> dict:
    return length_match.analyze_length_match(pcb, groups, tolerance_mm=tolerance_mm)


def test_a_lone_half_is_named_beside_a_pair_and_keeps_the_verdict_open(tmp_path):
    res = _match(_renamed(tmp_path, UART_TX="CANH"))
    assert [(g["group"], g["matched"]) for g in res["groups"]] == [("USB_DP/USB_DN", True)]
    (row,) = res["not_checked"]
    assert (row["group"], row["net"]) == (None, "CANH")
    assert "one half of a differential pair" in row["why"] and row["why"] in res["warnings"]
    assert res["all_matched"] is None


def test_a_missed_pair_stays_missed_beside_a_lone_half(tmp_path):
    assert _match(_renamed(tmp_path, UART_TX="CANH"), tolerance_mm=0.0)["all_matched"] is False


def test_a_passed_over_plus_and_minus_is_a_warning_and_no_more(tmp_path):
    res = _match(_renamed(tmp_path, UART_TX="SPK+", UART_RX="SPK-"))
    assert res["all_matched"] is True and res["not_checked"] == []
    (said,) = [w for w in res["warnings"] if "SPK+ / SPK-" in w]
    assert "Not taken for a pair" in said


def test_a_board_with_neither_reads_as_before():
    res = _match(ROOT / USB_UART)
    assert res["all_matched"] is True and res["not_checked"] == []
    assert not any("pair" in w for w in res["warnings"])


def test_groups_that_were_given_are_all_that_is_asked(tmp_path):
    pcb = _renamed(tmp_path, UART_TX="CANH", UART_RX="SPK+", VBUS="SPK-")
    res = _match(pcb, {"usb": ["USB_DP", "USB_DN"]})
    assert res["all_matched"] is True and res["not_checked"] == []
    assert not any("CANH" in w or "SPK" in w for w in res["warnings"])


def test_with_no_pair_at_all_they_are_said_once(tmp_path):
    res = _match(_renamed(tmp_path, USB_DN="OTHER"))
    (row,) = res["not_checked"]
    assert "USB_DP" in row["why"] and res["all_matched"] is None


def test_the_review_row_counts_the_lone_half(tmp_path):
    pcb = _renamed(tmp_path, UART_TX="CANH")
    review = SimpleNamespace(pcb=pcb, routed=lambda: True,
                             args=lambda _name: {"tolerance_mm": 1.0})
    row = design_review_rows.length_match(review)
    assert (row["status"], row["unassessed"]) == ("partly_assessed", 1)
    assert "CANH" in row["unassessed_reasons"][0]["reason"]
    review.pcb = ROOT / USB_UART
    assert design_review_rows.length_match(review)["status"] == "pass"
