"""#1157: a line that runs through a part is laid out as two nets. Both halves kept
``diff_pair_with``, and the parse of the changed spec called that a net paired with two others."""
from __future__ import annotations

import copy

import pytest
from silkrein.authoring.sheets import check_sheets, compose_sheets
from silkrein.core.cli import KiCadCli
from silkrein.parts.authoring.pcb.spec_parse import parse_spec
from silkrein.parts.authoring.stock_symbols import stock_index
from silkrein.schematic.authoring.rule_layout.pulls import APART, cut_off
from silkrein.schematic.authoring.rule_layout.split_nets import HALF, halves

from tests._circuits_366 import written
from tests._two_sheets_719 import saved

_PARTS = """
J1 | USB-C | Connector:USB_C_Receptacle_USB2.0_14P |
  Connector_USB:USB_C_Receptacle_GCT_USB4105-xx-A_16P_TopMnt_Horizontal
D1 | {array} | Power_Protection:{array} | {footprint}
R1 | 5.1k
R2 | 5.1k
C1 | 1uF
J2 | Host | x4
"""
_NETS = """
VBUS: J1.A4 J1.A9 J1.B4 J1.B9 D1.5 C1.1 J2.1
CC1: J1.A5 R1.1
CC2: J1.B5 R2.1
GND: J1.A1 J1.A12 J1.B1 J1.B12 D1.2 C1.2 R1.2 R2.2 J2.4
USB_DP: J1.A6 J1.B6 D1.1 D1.6 J2.2
USB_DN: J1.A7 J1.B7 D1.3 D1.4 J2.3
"""
_ARRAYS = {"USBLC6-2SC6": "Package_TO_SOT_SMD:SOT-23-6", "USBLC6-2P6": "Package_TO_SOT_SMD:SOT-666"}
ONE, BOTH = {"USB_DP": "USB_DN"}, {"USB_DP": "USB_DN", "USB_DN": "USB_DP"}


@pytest.fixture(scope="module", autouse=True)
def _needs_kicad():
    try:
        KiCadCli()
    except FileNotFoundError:
        pytest.skip("kicad-cli is not installed")
    if not {f"Power_Protection:{a}" for a in _ARRAYS} <= set(stock_index()):
        pytest.skip("KiCad's symbol libraries are not installed")


def _usb(array="USBLC6-2SC6", said=None):
    """``said``: ``{net: {key: value}}`` to write on the nets."""
    spec = written(_PARTS.format(array=array, footprint=_ARRAYS[array]), _NETS)
    for n in spec["nets"]:
        n.update((said or {}).get(n["name"], {}))
    return spec


def _paired(legs):
    return {n: {"diff_pair_with": other} for n, other in legs.items()}


def _drawings(folder):
    return {p.name: p.read_bytes() for p in sorted(folder.glob("*.kicad_sch"))}


@pytest.mark.parametrize(("array", "legs"), [
    ("USBLC6-2SC6", ONE), ("USBLC6-2SC6", BOTH), ("USBLC6-2P6", {"USB_DN": "USB_DP"})])
def test_a_declared_pair_through_an_array_is_drawn_as_the_same_sheet_without_it(
        tmp_path, array, legs):
    got = {}
    for name, said in (("with", _paired(legs)), ("without", {})):
        (folder := tmp_path / name).mkdir()
        path = saved(folder, _usb(array, said))
        assert check_sheets(path)["ok"]
        done = compose_sheets(path, folder / "out", "x", effort="preview", render=False)
        assert done["ok"], done
        got[name] = _drawings(folder / "out")
    assert got["with"] == got["without"]


def test_build_project_draws_the_pair_by_the_rules_when_asked(tmp_path):
    from silkrein.authoring.authoring.project_builder import build_project
    got = build_project(_usb(said=_paired(ONE)), tmp_path, project_name="x", sheet_layout="rule")
    assert got["sheet_layout"]["drawn_by"] == "rule", got["sheet_layout"]
    assert got["netlist_partition"]["ok"]


def test_a_net_paired_with_two_others_is_still_refused(tmp_path):
    said = _paired({"USB_DP": "USB_DN", "CC1": "USB_DN"})
    got = check_sheets(saved(tmp_path, _usb(said=said)))
    assert not got["ok"] and "paired with both" in got["errors"][0]["message"]


def test_each_half_keeps_what_is_true_of_it():
    """A driver or a consumer is a pin of the net, so it goes with its pin."""
    said = {"USB_DP": {"diff_pair_with": "USB_DN", "driver": "J2/2", "consumers": ["D1/1", "D1/6"],
                       "impedance_ohm": 90}, "USB_DN": {}}
    spec = _usb(said=said)
    before = copy.deepcopy(spec)
    kinds = {"J1": "connector", "J2": "connector", "D1": "diode"}
    nets = {n["name"]: n for n in halves(spec, (), kinds)["nets"]}
    parse_spec({**spec, "nets": list(nets.values())}, strict=False)
    pieces = [nets["USB_DP"], nets["USB_DP" + HALF]]
    pins = [{f"{r}/{p}" for r, p in n["nodes"]} for n in pieces]
    assert all("diff_pair_with" not in n and n["impedance_ohm"] == 90 for n in pieces)
    assert [n.get("driver") for n in pieces] == ["J2/2" if "J2/2" in own else None for own in pins]
    assert [n.get("consumers", []) for n in pieces] == [
        [c for c in ("D1/1", "D1/6") if c in own] for own in pins]
    assert spec == before


def test_the_pins_that_only_a_name_joins_have_no_pair_either():
    nets = [{"name": "A", "nodes": [["U1", "1"], ["R1", "1"], ["J1", "1"]], "diff_pair_with": "B",
             "driver": "J1/1"}, {"name": "B", "nodes": [["U1", "2"]], "diff_pair_with": "A"}]
    near, far, other = cut_off(nets, {"A": [("U1", "1"), ("R1", "1")]})
    assert near == {"name": "A", "nodes": [["U1", "1"], ["R1", "1"]]}
    assert far == {"name": "A" + APART, "nodes": [["J1", "1"]], "driver": "J1/1"}
    assert other == nets[1], "a net that is not cut stays as it is"
