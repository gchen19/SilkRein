"""One recogniser of differential pairs by name, in every place that asks (#852).

``PAIRS`` is the finder's list of 20 common spellings plus the ones the owner named;
``NOT_PAIRS`` are the names a looser rule takes for a pair.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from silkrein.analysis.analysis import NetGraph, annotate
from silkrein.analysis.analysis.impedance import analyze_impedance
from silkrein.core.analysis.diff_pairs import board_diff_pairs, half_pairs, read_leg
from silkrein.core.analysis.length_match import analyze_length_match, find_diff_pairs
from silkrein.core.authoring.diff_pair_coupling import class_pairs, kicad_pairs
from silkrein.parts.symbols.banking import diff_pair_key

import kicad_mcp  # noqa: F401

FIXTURES = Path(__file__).parent / "fixtures" / "diff_pairs_852"

PAIRS = [
    ("USB_DP", "USB_DN"), ("USB_D+", "USB_D-"), ("USB_DP", "USB_DM"), ("DP", "DN"), ("D+", "D-"),
    ("ETH_TXP", "ETH_TXN"), ("TX0+", "TX0-"), ("CANH", "CANL"), ("CAN_H", "CAN_L"),
    ("LVDS_CLKP", "LVDS_CLKN"), ("CLK_P", "CLK_N"), ("RS485_A", "RS485_B"),
    ("PCIE_TX_DP", "PCIE_TX_DN"), ("CLK_POS", "CLK_NEG"), ("USB_DP_CONN", "USB_DN_CONN"),
    ("/USB_DP", "/USB_DN"), ("HDMI_D0+", "HDMI_D0-"), ("MIPI_D0_P", "MIPI_D0_N"),
    ("USB_P", "USB_N"), ("LVDS_P", "LVDS_N"),
    # beside the 20
    ("USB_DP_R", "USB_DM_R"), ("Net-(U6-DP1)", "Net-(U6-DM1)"), ("RXp", "RXn"),
    ("RX_P1", "RX_N1"), ("D1_P", "D1_M"), ("CAN1_H", "CAN1_L"), ("/node/USB_D+", "/node/USB_D-"),
]
#: Names that are two nets and not one pair.
NOT_PAIRS = [
    ("MOSI", "MISO"), ("EN_P", "EN_N"), ("SPI_A", "SPI_B"), ("BUS_A", "BUS_B"), ("A", "B"),
    ("BAT+", "BAT-"), ("VPOS", "VNEG"), ("GATE_H", "GATE_L"), ("V+", "V-"), ("+5V", "-5V"),
    ("VBAT_P", "VBAT_N"), ("LED+", "LED-"), ("PWR+", "PWR-"), ("VIP", "VIN"), ("SEL_H", "SEL_L"),
    ("MOTOR_A", "MOTOR_B"), ("STEP", "STEN"), ("V_POS", "V_NEG"), ("IN+", "IN-"),
    # each a leg, of different pairs
    ("LVDS_TX_P", "LVDS_RX_N"), ("USB_DP", "USB_DM_CONN"), ("/a/D+", "/b/D-"),
    ("RX_P1", "RX_N2"), ("CAN1_H", "CAN2_L"),
]


def _graph(names, declared=None) -> NetGraph:
    nets = [{"name": n, "code": i, "nodes": []} for i, n in enumerate(names, 1)]
    g = NetGraph.from_describe({"components": [], "nets": nets,
                                "net_constraints": declared or {}})
    annotate(g)
    return g


# --- the table, in every caller ---------------------------------------------------

@pytest.mark.parametrize("pair", PAIRS, ids="/".join)
def test_a_pair_is_a_pair_in_every_caller(pair):
    pos, neg = pair
    names = [neg, "GND", "+3V3", "SCL", pos]
    assert find_diff_pairs(names) == [pair]
    assert half_pairs(names) == []
    assert class_pairs(names)[0] == [pair]
    tags = _graph(names).net_tags
    assert (tags[pos].diff_partner, tags[neg].diff_partner) == (neg, pos)
    assert tags[pos].signal_class == tags[neg].signal_class == "diff_pair"
    keys = [diff_pair_key(n.rsplit("/", 1)[-1]) for n in pair]      # a pin has no sheet path
    assert keys[0][0] == keys[1][0] and (keys[0][1], keys[1][1]) == (0, 1)


@pytest.mark.parametrize("names", NOT_PAIRS, ids="/".join)
def test_what_is_no_pair_is_one_in_no_caller(names):
    assert find_diff_pairs(names) == []
    assert all(t.diff_partner is None for t in _graph(names).net_tags.values())
    if not kicad_pairs(*names):         # in a class of its own KiCad's DRC pairs BAT+ / BAT-
        assert class_pairs([*names, "X"])[0] == []


def test_two_pairs_of_one_board_stay_two():
    """The three mix-ups of a key that drops more than the polarity."""
    assert find_diff_pairs(["LVDS_TX_P", "LVDS_TX_N", "LVDS_RX_P", "LVDS_RX_N"]) == [
        ("LVDS_RX_P", "LVDS_RX_N"), ("LVDS_TX_P", "LVDS_TX_N")]
    assert find_diff_pairs(["USB_DP", "USB_DM", "USB_DP_CONN", "USB_DM_CONN"]) == [
        ("USB_DP", "USB_DM"), ("USB_DP_CONN", "USB_DM_CONN")]
    # KiCad tells names apart by case
    assert len(find_diff_pairs(["USB_D+", "USB_D-", "usb_d+", "usb_d-"])) == 2
    everything = [n for p in PAIRS for n in p]
    found = find_diff_pairs(everything)
    assert len({n for p in found for n in p}) == 2 * len(found)
    # USB_DP has two candidates here, USB_DM and USB_DN; every other pair is found whole
    assert set(PAIRS) - set(found) == {("USB_DP", "USB_DN")}


def test_the_order_does_not_depend_on_the_order_of_the_nets():
    names = [n for p in PAIRS for n in p]
    assert find_diff_pairs(names) == find_diff_pairs(reversed(names))


def test_no_pair_that_main_found_is_lost():
    """``main_pairs.json``: what ``find_diff_pairs`` returned before #852 on every fixture of
    this repository that has a pair (equal lists once)."""
    was = json.loads((FIXTURES / "main_pairs.json").read_text())
    assert len(was) > 20
    for where, pairs in was.items():
        names = [n for p in pairs for n in p]
        assert {frozenset(p) for p in find_diff_pairs(names)} >= set(map(frozenset, pairs)), where


def test_a_drawn_sheet_names_the_pair_for_the_board():
    """Without its name on the sheet the board of a rule-drawn CAN node had ``Net-(J2-Pin_1)``
    where the spec says ``CANH``, and no check could see the pair."""
    from silkrein.schematic.authoring.rule_layout.board_names import board_nets
    from silkrein.schematic.authoring.rule_layout.model import Model
    from silkrein.schematic.authoring.rule_layout.reading import Reading

    from tests._circuits_366 import circuit
    spec = circuit("can_transceiver")
    assert board_nets(Model(spec, Reading(spec))) == {"CANH", "CANL"}


# --- what looks like half a pair ----------------------------------------------------

@pytest.mark.parametrize(("names", "halves"), [
    (["USB_DP", "GND"], ["USB_DP"]), (["CANH", "TXD"], ["CANH"]), (["USB_D-"], ["USB_D-"]),
    # there, and not certain: the reader says
    (["IN+", "IN-", "OUT"], ["IN+", "IN-"]), (["INP", "INN"], ["INN", "INP"]),
    # active low, a supply's pole, a data mask, KiCad's own name for an op-amp input, ports
    (["RESET_N", "TPS61235P_EN_N", "RD_N", "BKPT-"], []), (["BAT+", "GND"], []), (["DM0"], []),
    (["Net-(U50-IN+)", "Net-(U50-IN-)"], []), (["PC-13", "GPIO_A", "STEP", "SCL"], [])])
def test_half_pairs(names, halves):
    assert half_pairs(names) == halves


def test_a_symbol_keeps_the_poles_of_a_reference_together_too():
    assert diff_pair_key("VREF+") == ("VREF", 0) and read_leg("VREF+") is None
    assert diff_pair_key("VIN") is None and diff_pair_key("EN") is None


# --- on a board -----------------------------------------------------------------------

def _board(tmp_path: Path, nets: dict[str, float], *, project: dict | None = None) -> Path:
    """One straight track per net: ``{name: length}``."""
    rows = "".join(f'  (net {i} "{n}")\n' for i, n in enumerate(nets, 1))
    tracks = "".join(
        f'  (segment (start 100 {100 + i}) (end {100 + mm} {100 + i}) (width 0.2) '
        f'(layer "F.Cu") (net {i}))\n' for i, mm in enumerate(nets.values(), 1))
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text('(kicad_pcb (version 20241229) (generator "t")\n  (general (thickness 1.6))\n'
                   '  (layers (0 "F.Cu" signal) (2 "B.Cu" signal))\n  (net 0 "")\n'
                   f"{rows}{tracks})\n")
    pcb.with_suffix(".kicad_pro").write_text(json.dumps(project or {}))
    return pcb


@pytest.mark.parametrize("pair", PAIRS[:20], ids="/".join)
def test_a_routed_pair_is_measured(tmp_path, pair):
    pcb = _board(tmp_path, {pair[0]: 10, pair[1]: 12, "LED1": 5})
    got = analyze_length_match(pcb, tolerance_mm=0.5)
    assert [(g["group"], g["matched"]) for g in got["groups"]] == [("/".join(pair), False)]
    assert [tuple(p["pair"]) for p in analyze_impedance(pcb)["diff_pairs"]] == [pair]


def test_a_declared_pair_comes_first(tmp_path):
    """Whatever the two legs are called, and over a pairing by name."""
    said = {"USB_DP": {"diff_pair_with": "USB_DN_ESD"}, "DATA_1": {"diff_pair_with": "DATA_2"}}
    pcb = _board(tmp_path, dict.fromkeys(
        ("USB_DP", "USB_DN", "USB_DN_ESD", "DATA_1", "DATA_2", "CANH", "CANL"), 10),
        project={"text_variables": {"SILKREIN_NET_CONSTRAINTS": json.dumps(said)}})
    pairs = [("USB_DP", "USB_DN_ESD"), ("DATA_1", "DATA_2"), ("CANH", "CANL")]
    assert board_diff_pairs(pcb, ["USB_DP", "USB_DN", "USB_DN_ESD", "DATA_1", "DATA_2",
                                  "CANH", "CANL"]) == pairs
    assert [g["group"] for g in analyze_length_match(pcb)["groups"]] == ["/".join(p) for p in pairs]
    assert {tuple(p["pair"]) for p in analyze_impedance(pcb)["diff_pairs"]} == set(pairs)


def test_a_net_class_with_a_differential_target_names_its_pair(tmp_path):
    pcb = _board(tmp_path, dict.fromkeys(("LEFT", "RIGHT", "CANH", "CANL"), 10), project={
        "net_settings": {"classes": [{"name": "Link", "diff_pair_gap": 0.15}],
                         "netclass_patterns": [{"pattern": n, "netclass": "Link"}
                                               for n in ("LEFT", "RIGHT")]}})
    names = ["LEFT", "RIGHT", "CANH", "CANL"]
    assert board_diff_pairs(pcb, names) == [("CANH", "CANL")]     # no target: only a class
    pcb.with_suffix(".kicad_dru").write_text(
        '(version 1)\n(rule "zdiff100_Link"\n'
        "\t(condition \"A.NetClass == 'Link'\")\n"
        "\t(constraint track_width (min 0.1mm) (opt 0.12mm) (max 0.14mm))\n"
        "\t(constraint diff_pair_gap (opt 0.15mm)))\n")
    assert board_diff_pairs(pcb, names) == [("LEFT", "RIGHT"), ("CANH", "CANL")]


def test_the_report_and_the_review_row_name_the_half_pairs(tmp_path, monkeypatch):
    from silkrein.server import design_review_rows as rows
    pcb = _board(tmp_path, {"IN+": 10, "IN-": 12, "LED1": 5})
    got = analyze_length_match(pcb)
    assert got["half_pairs"] == ["IN+", "IN-"]
    assert got["not_checked"][0]["why"] == (
        "no group given and no differential pair recognised. Nets that look like one half: "
        "IN+, IN-. Pass groups, or name the pair in the spec (diff_pair_with)")
    assert got["all_matched"] is None

    class _Review:
        def __init__(self, board):
            self.pcb = board

        def routed(self):
            return True

        def args(self, _row):
            return {"tolerance_mm": 5}

    row = rows.length_match(_Review(pcb))
    assert row["status"] == "not_assessed"
    assert "Nets that look like one half: IN+, IN-." in row["reason"]
    pcb = _board(tmp_path, {"IN+": 10, "IN-": 12, "CANH": 5, "CANL": 5})
    row = rows.length_match(_Review(pcb))
    assert (row["status"], row["pairs"], row["half_pairs"]) == ("pass", 1, ["IN+", "IN-"])
