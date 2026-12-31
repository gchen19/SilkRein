"""#1156: ``decouples`` and ``diff_pair_with`` may name something on another block or sheet. The
slice of the spec that one of them is drawn from kept the name, and its parse refused it."""
from __future__ import annotations

import copy

import pytest
from silkrein.authoring.sheets import check_sheets, compose_sheets
from silkrein.core.cli import KiCadCli
from silkrein.parts.authoring.pcb.spec_parse import parse_spec
from silkrein.parts.authoring.stock_symbols import stock_index
from silkrein.schematic.authoring.block_sheets import Circuit
from silkrein.schematic.authoring.block_sheets.circuit import without_paths
from silkrein.schematic.authoring.block_sheets.project import _block_spec
from silkrein.schematic.authoring.sch.hierarchy import _subset_spec_dict_for_sheet

from tests._circuits_366 import written
from tests._two_sheets_719 import saved

_REGULATOR = """
J1 | 5 V in | x2
U1 | AP2112K-3.3 | Regulator_Linear:AP2112K-3.3 | Package_TO_SOT_SMD:SOT-23-5
C1 | 1uF
C2 | 1uF
R1 | 1k
D1 | LED | Device:LED | LED_SMD:LED_0603_1608Metric
"""
_REGULATOR_NETS = """
+5V: J1.1 U1.1 U1.3 C1.1
+3V3: U1.5 C2.1 R1.1
LED_A: R1.2 D1.2
GND: J1.2 U1.2 C1.2 C2.2 D1.1
"""
_CAN = """
U1 | SN65HVD230 | Interface_CAN_LIN:SN65HVD230 | Package_SO:SOIC-8_3.9x4.9mm_P1.27mm
J1 | Bus | x2
J3 | Controller | x4
R1 | 120
R2 | 10k
C1 | 100nF
R9 | 1k
J2 | Test | x2
"""
_CAN_NETS = """
+3V3: J3.1 U1.3 C1.1
GND: J3.2 U1.2 C1.2 R2.2 J2.2
CAN_TX: J3.3 U1.1
CAN_RX: J3.4 U1.4
CAN_RS: U1.8 R2.1
CANH: U1.7 J1.1 R1.1 R9.1
CANL: U1.6 J1.2 R1.2
TEST: R9.2 J2.1
"""


def _blocks(spec, **blocks):
    return spec | {"clusters": [{"name": n, "title": n.capitalize(), "parts": refs.split()}
                                for n, refs in blocks.items()]}


def _decoupler():
    """C2 serves the output of U1 and stands in the block of the lamp."""
    spec = written(_REGULATOR, _REGULATOR_NETS)
    next(p for p in spec["parts"] if p["ref"] == "C2")["decouples"] = "U1.5"
    next(p for p in spec["parts"] if p["ref"] == "U1")["no_connect"] = {"4": "NC"}
    return _blocks(spec, regulator="J1 U1 C1", lamp="R1 D1 C2")


def _pair(names=None):
    """CANH is the declared partner of CANL, and goes on alone to a second block."""
    spec = written(_CAN, _CAN_NETS)
    next(n for n in spec["nets"] if n["name"] == "CANH")["diff_pair_with"] = "CANL"
    for n in spec["nets"]:
        for k in ("name", "diff_pair_with"):
            if k in n:
                n[k] = (names or {}).get(n[k], n[k])
    return _blocks(spec, transceiver="U1 J1 J3 R1 R2 C1", test="R9 J2")


def _cut(spec, sheet_of):
    """``{sheet: (decouples of its parts, diff_pair_with of its nets)}``"""
    out = {}
    for sheet in sorted(set(sheet_of.values())):
        sub = _subset_spec_dict_for_sheet(spec, sheet, sheet_of)
        parse_spec(sub, strict=False)
        out[sheet] = ({p["ref"]: p["decouples"] for p in sub["parts"] if "decouples" in p},
                      {n["name"]: n["diff_pair_with"] for n in sub["nets"]
                       if "diff_pair_with" in n})
    return out


def _parts(*refs, **decouples):
    return [{"ref": r, "value": "1", "symbol": "Device:C", "footprint": "0603",
             **({"decouples": decouples[r]} if r in decouples else {})} for r in refs]


def test_a_target_on_the_sheet_stays_and_one_on_another_sheet_goes():
    spec = {"parts": _parts("U1", "U2", "C1", "C2", "C3", C1="U1.1", C2="U2", C3="U2.1"),
            "nets": [{"name": "A_P", "nodes": [["U1", "1"], ["C1", "1"], ["C2", "1"]],
                      "diff_pair_with": "A_N"},
                     {"name": "A_N", "nodes": [["U1", "2"], ["C1", "2"]]},
                     {"name": "GND", "nodes": [["U2", "2"], ["C3", "2"]]}]}
    before = copy.deepcopy(spec)
    at = {"U1": "a", "C1": "a", "U2": "b", "C2": "b", "C3": "a"}
    assert _cut(spec, at) == {"a": ({"C1": "U1.1"}, {"A_P": "A_N"}), "b": ({"C2": "U2"}, {})}
    assert spec == before, "the board is laid out from the whole spec"


def test_a_name_that_the_whole_spec_does_not_have_is_still_refused():
    spec = {"parts": _parts("U1", "C1", C1="U9.1"),
            "nets": [{"name": "A", "nodes": [["U1", "1"], ["C1", "1"]]}]}
    with pytest.raises(ValueError, match="U9"):
        _cut(spec, {"U1": "a", "C1": "a"})
    del spec["parts"][1]["decouples"]
    spec["nets"][0]["diff_pair_with"] = "Z"
    with pytest.raises(ValueError, match="'Z' is not another net"):
        _cut(spec, {"U1": "a", "C1": "a"})


@pytest.mark.parametrize("names", [
    {"CANH": "bus/A1", "CANL": "bus/B1"}, {"CANH": "/top/H", "CANL": "/top/L"}])
def test_a_leg_is_renamed_where_its_partner_names_it(names):
    nets = {n["name"]: n.get("diff_pair_with") for n in without_paths(_pair(names))["nets"]}
    (h, partner), = ((n, p) for n, p in nets.items() if p)
    assert partner in nets and "/" not in h + partner


def test_a_leg_keeps_its_partner_when_a_block_renames_that():
    net_class = {"SIG": ("S", "SIG"), "RET": ("P", "RET_SHOWN")}
    sub = {"parts": _parts("C1"), "nets": [
        {"name": "SIG", "nodes": [["C1", "1"]], "diff_pair_with": "RET"},
        {"name": "RET", "nodes": [["C1", "2"]]}]}
    sig, ret = _block_spec(sub, net_class, set())["nets"]
    assert sig["diff_pair_with"] == ret["name"] == "RET_SHOWN"


@pytest.fixture
def _kicad():
    try:
        KiCadCli()
    except FileNotFoundError:
        pytest.skip("kicad-cli is not installed")
    if "Interface_CAN_LIN:SN65HVD230" not in stock_index():
        pytest.skip("KiCad's symbol libraries are not installed")


@pytest.mark.usefixtures("_kicad")
@pytest.mark.parametrize("spec", [
    _decoupler(), _pair(), _pair({"CANH": "bus/A1", "CANL": "bus/B1"})],
    ids=["decouples", "pair", "pair with slashes"])
def test_every_block_is_drawn(tmp_path, spec):
    path = saved(tmp_path, spec)
    assert check_sheets(path)["ok"]
    got = compose_sheets(path, tmp_path / "out", "x", effort="preview", render=False)
    assert got["ok"] and got["parts_not_drawn"] == [], got


@pytest.mark.usefixtures("_kicad")
def test_the_capacitor_still_says_on_its_sheet_whom_it_serves(tmp_path):
    compose_sheets(saved(tmp_path, _decoupler()), tmp_path / "out", "x", effort="preview",
                   render=False)
    assert '"C2 is for U1.5"' in (tmp_path / "out" / "main.kicad_sch").read_text()


@pytest.mark.usefixtures("_kicad")
@pytest.mark.parametrize("spec", [_decoupler(), _pair()], ids=["decouples", "pair"])
def test_build_project_draws_the_circuit_on_two_sheets(tmp_path, spec):
    from silkrein.authoring.authoring.project_builder import build_project
    at = {r: c["name"] for c in spec["clusters"] for r in c["parts"]}
    flat = {"parts": [{**p, "sheet": at[p["ref"]]} for p in spec["parts"]], "nets": spec["nets"]}
    got = build_project(flat, tmp_path, project_name="x", build_budget_seconds=15)
    assert got["netlist_partition"]["ok"], got["netlist_partition"]
    assert {f.stem for f in tmp_path.glob("*.kicad_sch")} == {"x", *at.values()}


def test_the_circuit_reads_the_pair_under_its_new_names():
    if "Interface_CAN_LIN:SN65HVD230" not in stock_index():
        pytest.skip("KiCad's symbol libraries are not installed")
    spec = {k: v for k, v in _pair({"CANH": "bus/A1", "CANL": "bus/B1"}).items()
            if k != "clusters"}
    assert {"bus_A1", "bus_B1"} <= set(Circuit(without_paths(spec)).on)
