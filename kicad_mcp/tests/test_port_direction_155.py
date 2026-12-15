"""#155 — a cross-sheet net's port has a direction PER SHEET.

``NetSpec.direction`` is one value per net, so ``"direction": "out"`` on a
hierarchical net drew ``(shape output)`` on the driver's sheet and on the
receiver's alike (``sensor_node``: SCL ``output`` on both ``mcu`` and
``sensor``). ``sch/port_direction.py`` now answers per sheet:

* a per-sheet mapping in the spec, ``"direction": {"tx": "out", "rx": "in"}``;
* else the R25 ``driver`` (already per sheet before this issue — see
  ``test_phase_4c_text_2``), else the one-value form, drawn as before;
* else, for a hierarchical net with no direction at all, the pin types: the
  one sheet that holds the net's output pins is ``output``, the rest ``input``.

The fixture is two inverters, ``tx`` driving ``rx`` over the hierarchical net
LINK: U1's output pin on one sheet, U2's input pin on the other.

What KiCad checks (10.0.0, measured for this issue): nothing about a port's
direction. A sheet pin whose shape differs from its hierarchical label's, and
an ``input`` port on the sheet that drives the net, both pass ERC with every
severity on. So the ERC assertions below prove the build stays clean, not
that the directions are right; the shape assertions do that.
"""
from __future__ import annotations

import copy
import json
import re
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest
from silkroute.schematic.authoring.sch import port_direction as pd

from kicad_mcp.authoring import build_project, describe_net, parse_spec
from kicad_mcp.cli import KiCadCli

_needs_cli = pytest.mark.skipif(
    shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")

_HDR = "Connector_PinHeader_2.54mm:PinHeader_1x03_P2.54mm_Vertical"
LINK_SPEC = {
    "parts": [
        {"ref": "J1", "value": "IN", "symbol": "Connector_Generic:Conn_01x03",
         "footprint": _HDR, "sheet": "tx"},
        {"ref": "U1", "value": "74LVC1G04", "symbol": "74xGxx:74LVC1G04",
         "footprint": "Package_TO_SOT_SMD:SOT-23-5", "sheet": "tx"},
        {"ref": "U2", "value": "74LVC1G04", "symbol": "74xGxx:74LVC1G04",
         "footprint": "Package_TO_SOT_SMD:SOT-23-5", "sheet": "rx"},
        {"ref": "J2", "value": "OUT", "symbol": "Connector_Generic:Conn_01x03",
         "footprint": _HDR, "sheet": "rx"},
    ],
    "nets": [
        {"name": "+3V3", "nodes": [["J1", "1"], ["U1", "5"], ["U2", "5"], ["J2", "1"]]},
        {"name": "GND", "nodes": [["J1", "3"], ["U1", "3"], ["U2", "3"], ["J2", "3"]]},
        {"name": "DIN", "nodes": [["J1", "2"], ["U1", "2"]]},
        {"name": "LINK", "nodes": [["U1", "4"], ["U2", "2"]], "net_style": "hierarchical"},
        {"name": "DOUT", "nodes": [["U2", "4"], ["J2", "2"]]},
    ],
}


def _spec(**link) -> dict:
    spec = copy.deepcopy(LINK_SPEC)
    next(n for n in spec["nets"] if n["name"] == "LINK").update(link)
    return spec


# --- the rule, on plain objects ------------------------------------------------

_SHEET = {"U1": "tx", "U2": "rx", "U3": "rx", "R1": "tx", "R2": "rx"}


def _net(nodes, **kw):
    return SimpleNamespace(name="N", nodes=nodes, direction=None, driver=None,
                           direction_by_sheet={}, **kw)


def _types(table):
    return lambda ref, pad: table.get((ref, pad))


def test_pin_types_name_the_driving_sheet():
    net = _net([("U1", "4"), ("U2", "2"), ("U3", "2")])
    types = _types({("U1", "4"): "output", ("U2", "2"): "input", ("U3", "2"): "input"})
    assert pd.derive_from_pin_types(net, _SHEET, types) == {"tx": "output", "rx": "input"}
    power = _types({("U1", "4"): "power_out", ("U2", "2"): "power_in"})
    assert pd.derive_from_pin_types(_net([("U1", "4"), ("U2", "2")]), _SHEET, power) == {
        "tx": "output", "rx": "input"}


@pytest.mark.parametrize("table", [
    # a bidirectional pin anywhere: the net has no one driver
    {("U1", "4"): "output", ("U2", "2"): "bidirectional"},
    {("U1", "4"): "open_collector", ("U2", "2"): "input"},
    {("U1", "4"): "tri_state", ("U2", "2"): "input"},
    # output pins on both sheets
    {("U1", "4"): "output", ("U2", "2"): "output"},
    # nothing drives: passives, or pins the catalog cannot type
    {("U1", "4"): "passive", ("U2", "2"): "passive"},
    {("U1", "4"): "input", ("U2", "2"): "input"},
    {},
    # a driver, but the other sheet only holds a passive: who reads it is not said
    {("U1", "4"): "output", ("U2", "2"): "passive"},
])
def test_pin_types_that_do_not_decide_say_nothing(table):
    net = _net([("U1", "4"), ("U2", "2")])
    assert pd.derive_from_pin_types(net, _SHEET, _types(table)) == {}
    assert pd.sheet_port_shape(net, "tx", _SHEET, style="hierarchical",
                               pin_type_of=_types(table)) == ("bidirectional", "default")


def test_a_net_on_one_sheet_has_no_direction_to_derive():
    net = _net([("U2", "2"), ("U3", "4")])
    types = _types({("U2", "2"): "input", ("U3", "4"): "output"})
    assert pd.derive_from_pin_types(net, _SHEET, types) == {}


def test_the_order_of_the_rules():
    types = _types({("U1", "4"): "output", ("U2", "2"): "input"})
    nodes = [("U1", "4"), ("U2", "2")]

    def shape(sheet, style="hierarchical", **kw):
        net = _net(nodes)
        vars(net).update(kw)
        return pd.sheet_port_shape(net, sheet, _SHEET, style=style, pin_type_of=types)

    # 4. pin types, hierarchical nets only
    assert shape("tx") == ("output", "pin_types") and shape("rx") == ("input", "pin_types")
    assert shape("tx", style="global") == ("bidirectional", "default")
    # 3. the one-value form: the same shape on every sheet, pin types not asked
    assert shape("tx", direction="in") == ("input", "spec")
    assert shape("rx", direction="in") == ("input", "spec")
    assert shape("rx", direction="tri", style="global") == ("tri_state", "spec")
    # 2. the driver, on either style
    assert shape("tx", driver="U2/2") == ("input", "driver")
    assert shape("rx", driver="U2/2", style="global") == ("output", "driver")
    # 1. the per-sheet word wins over all of them, sheet by sheet
    stated = {"direction_by_sheet": {"tx": "bidir"}, "driver": "U1/4"}
    assert shape("tx", **stated) == ("bidirectional", "spec_sheet")
    assert shape("rx", **stated) == ("input", "driver")          # not in the mapping
    # an auto-split page reads its authored sheet's entry
    paged = {**_SHEET, "U2": "rx_p2"}
    net = _net(nodes)
    net.direction_by_sheet = {"rx": "in", "tx": "out"}
    assert pd.sheet_port_shape(net, "rx_p2", paged, style="hierarchical") == (
        "input", "spec_sheet")
    pd.check_sheet_names(SimpleNamespace(nets=[net]), paged)     # ``rx`` stands for ``rx_p2``


def test_driver_against_the_one_value_direction_still_warns():
    net = _net([("U1", "4"), ("U2", "2")])
    net.direction, net.driver = "in", "U1/4"
    with pytest.warns(UserWarning, match="Driver wins"):
        assert pd.sheet_port_shape(net, "tx", _SHEET, style="hierarchical") == (
            "output", "driver")


# --- the spec ------------------------------------------------------------------

def test_spec_takes_a_direction_per_sheet():
    circuit = parse_spec(_spec(direction={"tx": "out", "rx": "in"}))
    (link,) = [n for n in circuit.nets if n.name == "LINK"]
    assert link.direction is None
    assert link.direction_by_sheet == {"tx": "out", "rx": "in"}
    assert describe_net(circuit, "LINK")["direction_by_sheet"] == {"tx": "out", "rx": "in"}


def test_one_value_direction_parses_as_before():
    circuit = parse_spec(_spec(direction="out"))
    (link,) = [n for n in circuit.nets if n.name == "LINK"]
    assert link.direction == "out" and link.direction_by_sheet == {}
    assert "direction_by_sheet" not in describe_net(circuit, "LINK")
    (din,) = [n for n in circuit.nets if n.name == "DIN"]
    assert din.direction is None and din.direction_by_sheet == {}


@pytest.mark.parametrize("bad", [{}, {"tx": "output"}, {"tx": None}, {"": "in"}, {1: "in"}])
def test_a_malformed_per_sheet_direction_is_refused(bad):
    with pytest.raises(ValueError, match="per-sheet direction"):
        parse_spec(_spec(direction=bad))


def test_a_one_value_direction_outside_the_enum_is_still_refused():
    with pytest.raises(ValueError, match="NET_DIRECTION_ENUM"):
        parse_spec(_spec(direction="output"))


def test_a_direction_for_a_sheet_the_net_does_not_reach_is_refused(tmp_path):
    with pytest.raises(ValueError, match=r"LINK.*\['rxx'\].*\['rx', 'tx'\]"):
        build_project(_spec(direction={"tx": "out", "rxx": "in"}), tmp_path,
                      project_name="link", preserve_edits=False)


# --- the builds ----------------------------------------------------------------

_LABEL = re.compile(r'\(hierarchical_label "LINK"\n\t\t\(shape (\w+)\)')


def _ports(res: dict) -> dict:
    """``{sheet: (label shapes in the sub-sheet, pin shape on the root)}``."""
    root = Path(res["files"]["sch"]).read_text()
    out = {}
    for sub in res["sub_sheets"]:
        block = root[root.index(f'"Sheetname" "{sub["name"]}"'):]
        block = block[:block.index("(instances")]
        (pin,) = re.findall(r'\(pin "LINK" (\w+)', block)
        out[sub["name"]] = (sorted(set(_LABEL.findall(Path(sub["path"]).read_text()))), pin)
    return out


def _erc(res: dict, tmp: Path) -> list:
    r = KiCadCli().erc(Path(res["files"]["sch"]), report_path=tmp / "erc.json")
    assert r.report and len(r.report["sheets"]) == 3, "control: root + two sub-sheets checked"
    return [(s.get("path"), v["severity"], v["type"])
            for s in r.report["sheets"] for v in s.get("violations", [])]


def _build(tmp: Path, **link) -> dict:
    res = build_project(_spec(**link), tmp, project_name="link", preserve_edits=False)
    assert res["ok"] and res["netlist_partition"]["ok"] is True
    return res


@_needs_cli
def test_ports_follow_the_pin_types_when_the_spec_says_nothing(tmp_path):
    """The issue's "done when": the driver sheet's port is ``output`` and the
    receiver's ``input``, in the sub-sheet labels and in the root sheet pins."""
    res = _build(tmp_path)
    assert _ports(res) == {"tx": (["output"], "output"), "rx": (["input"], "input")}
    by_name = {s["name"]: s for s in res["sub_sheets"]}
    assert by_name["tx"]["pins"] == [("LINK", "output")]
    assert by_name["rx"]["pins"] == [("LINK", "input")]
    assert by_name["tx"]["pin_sources"] == {"LINK": "pin_types"}
    assert _erc(res, tmp_path) == []


@_needs_cli
def test_ports_follow_a_per_sheet_direction(tmp_path):
    """The mapping is the author's word: it is drawn even against the pin
    types (``tx`` holds the output pin and is told ``in`` here)."""
    res = _build(tmp_path, direction={"tx": "in", "rx": "out"})
    assert _ports(res) == {"tx": (["input"], "input"), "rx": (["output"], "output")}
    assert {s["name"]: s["pin_sources"] for s in res["sub_sheets"]} == {
        "tx": {"LINK": "spec_sheet"}, "rx": {"LINK": "spec_sheet"}}
    assert _erc(res, tmp_path) == []


@_needs_cli
def test_a_sheet_the_mapping_leaves_out_falls_back(tmp_path):
    res = _build(tmp_path, direction={"tx": "tri"})
    assert _ports(res) == {"tx": (["tri_state"], "tri_state"), "rx": (["input"], "input")}
    assert {s["name"]: s["pin_sources"]["LINK"] for s in res["sub_sheets"]} == {
        "tx": "spec_sheet", "rx": "pin_types"}
    assert _erc(res, tmp_path) == []


@_needs_cli
def test_one_value_direction_draws_the_same_shape_on_every_sheet(tmp_path):
    """Today's behaviour, kept: ``"direction": "out"`` is ``output`` on both
    sheets, whatever the pins are. (Byte-identity of the whole bundle against
    ``main`` was measured for the PR; this pins the shapes.)"""
    res = _build(tmp_path, direction="out")
    assert _ports(res) == {"tx": (["output"], "output"), "rx": (["output"], "output")}
    assert {s["name"]: s["pin_sources"]["LINK"] for s in res["sub_sheets"]} == {
        "tx": "spec", "rx": "spec"}
    assert _erc(res, tmp_path) == []


@_needs_cli
def test_a_global_net_with_no_direction_stays_bidirectional(tmp_path):
    """Pin types are asked for hierarchical nets only: every cross-sheet net
    of an ordinary build is a ``global`` one with no direction."""
    res = _build(tmp_path, net_style="global")
    for sub in res["sub_sheets"]:
        text = Path(sub["path"]).read_text()
        assert re.findall(r'\(global_label "LINK"\n\t\t\(shape (\w+)\)', text) == [
            "bidirectional"], sub["name"]
        assert sub["pins"] == [] and sub["pin_sources"] == {}


# --- rule 4 on a committed spec -------------------------------------------------

_FIXTURE = Path(__file__).parent / "data" / "port_direction_155" / "pin_type_ports.spec.json"


def _shapes(res: dict, net: str) -> dict:
    """``{sheet: (hierarchical-label shapes in the sub-sheet, root pin shapes)}``,
    read from the emitted files; every label and every pin, not a set."""
    root = Path(res["files"]["sch"]).read_text()
    label = re.compile(rf'\(hierarchical_label "{net}"\s+\(shape (\w+)\)')
    out = {}
    for sub in res["sub_sheets"]:
        block = root[root.index(f'"Sheetname" "{sub["name"]}"'):]
        block = block[:block.index("(instances")]
        out[sub["name"]] = (label.findall(Path(sub["path"]).read_text()),
                            re.findall(rf'\(pin "{net}" (\w+)', block))
    return out


@_needs_cli
def test_committed_spec_draws_ports_from_pin_types(tmp_path):
    """Rule 4 on a spec in git: CLK is hierarchical, has no ``direction`` and no
    ``driver``; ``driver`` holds its one output pin (U1/4), ``fanout`` two input
    pins (U2/2, U3/2). KiCad's ERC does not check a port's direction, so the
    shapes are read off the files."""
    spec = json.loads(_FIXTURE.read_text())
    clk = next(n for n in spec["nets"] if n["name"] == "CLK")
    assert clk.get("net_style") == "hierarchical", "control: the fixture's net is hierarchical"
    assert "direction" not in clk and "driver" not in clk, "control: only pin types decide"

    res = build_project(spec, tmp_path, project_name="pin_type_ports", preserve_edits=False)
    assert res["ok"] and res["netlist_partition"]["ok"] is True

    shapes = _shapes(res, "CLK")
    assert set(shapes) == {"driver", "fanout"}
    labels, pins = shapes["driver"]
    assert labels and set(labels) == {"output"} and pins == ["output"]
    labels, pins = shapes["fanout"]
    assert labels and set(labels) == {"input"} and pins == ["input"]

    by_name = {s["name"]: s for s in res["sub_sheets"]}
    assert by_name["driver"]["pins"] == [("CLK", "output")]
    assert by_name["fanout"]["pins"] == [("CLK", "input")]
    assert by_name["driver"]["pin_sources"] == {"CLK": "pin_types"}
    assert by_name["fanout"]["pin_sources"] == {"CLK": "pin_types"}
    assert _erc(res, tmp_path) == []
