"""#366: what a rebuild does with a sheet the rule layout drew and somebody changed since.

A part, or the whole sheet, stays where a hand put it; the rest is drawn round it; what the move
costs the drawing is a warning. When the search engine takes the sheet over, it starts from the
hand moves alone. A build that draws no sheet keeps the names the sheet gave the board.
"""
from __future__ import annotations

import copy
import json
import re
import subprocess
from pathlib import Path

import pytest
from silkrein.parts.authoring.stock_symbols import stock_index
from silkrein.schematic.authoring.lockfile import (
    extract_part_positions,
    load_lock,
    lock_path_for,
)
from silkrein.schematic.authoring.sch import rule_bridge
from silkrein.schematic.authoring.sch.caption_ink import text_overlaps

from tests._circuits_366 import circuit, nobody_named
from tests.test_rule_layout_symbols_366 import _erc
from tests.test_sheet_layout_366 import (
    C0402,
    R0402,
    _build,
    _divider,
    _move,
    _op_amps,
    _sheet,
    _switch,
)

pytestmark = pytest.mark.skipif("Device:R" not in stock_index(),
                                reason="KiCad's symbol libraries are not installed")
HEADER = "Connector_Generic:Conn_01x03"
HEADER_PADS = "Connector_PinHeader_2.54mm:PinHeader_1x03_P2.54mm_Vertical"


def _places(out: Path) -> dict:
    return {r: at for r, (at, _rot) in extract_part_positions(out / "p.kicad_sch").items()}


def _move_all(sch: Path, dx: float, dy: float) -> None:
    """Every item of the sheet moved, as after "select all"; the symbol copies stay."""
    text = sch.read_text()
    start = text.index("\t(sheet_instances")
    first = text.index("\n\t)\n", text.index("(lib_symbols")) + 4

    def to(m):
        return f"({m[1]} {round(float(m[2]) + dx, 4):g} {round(float(m[3]) + dy, 4):g}"

    body = re.sub(r"\((at|xy|start|end) (-?[\d.]+) (-?[\d.]+)", to, text[first:start])
    sch.write_text(text[:first] + body + text[start:])


def _grown(spec: dict) -> dict:
    """The switch with a monitor tap, a second header and a capacitor more."""
    spec = copy.deepcopy(spec)
    spec["parts"] += [
        {"ref": "J2", "value": "AUX", "symbol": HEADER, "footprint": HEADER_PADS},
        {"ref": "R5", "value": "1k", "symbol": "Device:R", "footprint": R0402},
        {"ref": "R6", "value": "1k", "symbol": "Device:R", "footprint": R0402},
        {"ref": "C5", "value": "1uF", "symbol": "Device:C", "footprint": C0402}]
    nets = {n["name"]: n["nodes"] for n in spec["nets"]}
    nets["+5V"] += [["J2", "1"], ["C5", "1"]]
    nets["GND"] += [["J2", "3"], ["R6", "2"], ["C5", "2"]]
    nets["DRIVE"] += [["R5", "1"]]
    spec["nets"].append({"name": "MON", "nodes": [["R5", "2"], ["R6", "1"], ["J2", "2"]]})
    return spec


# --- the sheet as a whole -----------------------------------------------------

@pytest.mark.parametrize("hand", [False, True])
def test_a_sheet_moved_as_a_whole_stays_there_at_every_rebuild(tmp_path, hand):
    _build(_switch(), tmp_path)
    sch = tmp_path / "p.kicad_sch"
    _move_all(sch, -25.4, -12.7)
    if hand:
        _move(sch, "C1", 7.62, 5.08)
    put = _places(tmp_path)
    for value in ("331", "332", "333"):
        spec = _switch()
        spec["parts"][4]["value"] = value
        r = _build(spec, tmp_path)
        assert r["sheet_layout"]["drawn_by"] == "rule", r["sheet_layout"]
        assert _places(tmp_path) == put


def test_a_part_moved_by_hand_stays_beside_its_neighbours_when_the_circuit_grows(tmp_path):
    _build(_switch(), tmp_path)
    sch = tmp_path / "p.kicad_sch"
    to = _move(sch, "Rpd", 2.54, 2.54)
    before = _places(tmp_path)
    r = _build(_grown(_switch()), tmp_path)
    assert r["sheet_layout"]["drawn_by"] == "rule", r["sheet_layout"]
    after = _places(tmp_path)
    assert after["Rpd"] == to
    stayed = [ref for ref in before if ref != "Rpd" and after[ref] == before[ref]]
    assert "Q1" in stayed or "Rg" in stayed, (before, after)


def test_a_kept_sheet_is_still_the_rule_layouts_when_it_must_be_redrawn(tmp_path):
    """``reuse_schematic=True`` keeps the sheet, hand-made changes and all; when the circuit
    changes the same engine draws it, and what was moved stays where it was put."""
    _build(_switch(), tmp_path)
    sch = tmp_path / "p.kicad_sch"
    _move_all(sch, -25.4, -12.7)
    spec = _switch()
    spec["parts"][4]["value"] = "331"
    _build(spec, tmp_path)                                      # now the mark holds the shift
    _move(sch, "C1", 7.62, 5.08)
    put, text = _places(tmp_path), sch.read_text()
    for _ in range(2):
        r = _build(spec, tmp_path, reuse_schematic=True)
        assert r["schematic_reused"]["schematic_reused"] is True
        assert (r["sheet_layout"]["drawn_by"], r["engine"]) == ("rule", "rule")
        assert "kept the sheet" in r["sheet_layout"]["reason"]
        assert sch.read_text() == text
    spec["parts"][4]["value"] = "332"
    r = _build(spec, tmp_path, reuse_schematic=True)
    assert "netlist changed" in r["schematic_reused"]["reason"]
    assert r["sheet_layout"]["drawn_by"] == "rule", r["sheet_layout"]
    assert r["sheet_layout"]["hand_placed"] == ["C1"]
    assert _places(tmp_path) == put
    assert _disagreements(tmp_path) == []


# --- one part -----------------------------------------------------------------

@pytest.mark.parametrize(("dx", "dy"), [(0, 1.27), (0, -1.27), (1.27, 0), (2.54, 0)])
def test_a_small_nudge_keeps_the_engine(tmp_path, dx, dy):
    """A net no wire can reach any more is joined by name; the sheet is not given up."""
    _build(_divider(), tmp_path)
    to = _move(tmp_path / "p.kicad_sch", "R1", dx, dy)
    r = _build(_divider(), tmp_path)
    assert r["sheet_layout"]["drawn_by"] == "rule", r["sheet_layout"]
    assert _places(tmp_path)["R1"] == to
    assert r["netlist_partition"]["ok"]
    assert r["lethal_wire_on_body"]["wire_through_body"] == 0


def test_a_part_put_back_is_no_longer_held(tmp_path):
    _build(_switch(), tmp_path)
    sch = tmp_path / "p.kicad_sch"
    _move(sch, "C1", 7.62, 5.08)
    assert _build(_switch(), tmp_path)["sheet_layout"]["hand_placed"] == ["C1"]
    _move(sch, "C1", -7.62, -5.08)
    r = _build(_switch(), tmp_path)
    assert "hand_placed" not in r["sheet_layout"]
    assert rule_bridge.read_mark(sch)["hand_placed"] == []


def test_a_rule_that_a_hand_move_breaks_is_a_warning_with_the_part(tmp_path, monkeypatch):
    """The rules are checked on the sheet that ships, and the owner of the move is told."""
    from silkrein.schematic.authoring.rule_layout import entry
    real, seen = entry.check_rules, []

    def looking(d, m, left=()):
        rules = real(d, m, left)
        seen.append(d.parts["C1"].at_mm)
        if len(seen) < 2:
            return rules
        import dataclasses
        return tuple(dataclasses.replace(r, met=False, findings=("seeded",)) if r.id == "O4"
                     else r for r in rules)

    _build(_switch(), tmp_path)
    to = _move(tmp_path / "p.kicad_sch", "C1", 7.62, 5.08)
    monkeypatch.setattr(entry, "check_rules", looking)
    r = _build(_switch(), tmp_path)
    assert seen[-1] == to
    assert r["sheet_layout"]["drawn_by"] == "rule", r["sheet_layout"]
    assert [m["rule"] for m in r["sheet_layout"]["rules_missed"]] == ["O4"]
    (said,) = [w for w in r["warnings"] if "put by hand" in w]
    assert said.startswith("C1 stands") and "O4 (seeded)" in said


# --- the search engine takes over ----------------------------------------------

@pytest.fixture(scope="module")
def searched(tmp_path_factory):
    out = tmp_path_factory.mktemp("searched")
    return _build(_divider(), out, sheet_layout="search"), out


def test_the_search_engine_does_not_inherit_the_places_of_the_rule_layout(searched, tmp_path):
    _build(_divider(), tmp_path)
    r = _build(_divider(), tmp_path, sheet_layout="search")
    assert r["sheet_layout"]["drawn_by"] == "search"
    assert _sheet(tmp_path) == _sheet(searched[1])


def test_a_takeover_keeps_what_was_moved_by_hand_and_says_so(tmp_path):
    _build(_divider(), tmp_path)
    to = _move(tmp_path / "p.kicad_sch", "J1", -5.08, 0)
    spec = _divider()
    spec["nets"][0]["net_style"] = "local"            # only the search engine reads it
    r = _build(spec, tmp_path)
    assert r["sheet_layout"]["drawn_by"] == "search"
    assert _places(tmp_path)["J1"] == to
    (said,) = [w for w in r["warnings"] if "drew it anew" in w]
    assert "net_style" in said and "Only J1" in said


def test_a_takeover_that_fails_leaves_the_lock_as_it_was(tmp_path):
    _build(_divider(), tmp_path)
    sch = tmp_path / "p.kicad_sch"
    lock = lock_path_for(sch)
    before = lock.read_text()
    msg = "seeded"
    with pytest.raises(RuntimeError, match=msg), rule_bridge.handed_over(sch, {}):
        assert load_lock(lock).parts == {}
        raise RuntimeError(msg)
    assert lock.read_text() == before


# --- a build that draws no sheet -------------------------------------------------

def _disagreements(out: Path) -> list[str]:
    report = out / "parity.json"
    subprocess.run(["kicad-cli", "pcb", "drc", "--schematic-parity", "--format", "json", "-o",
                    str(report), str(out / "p.kicad_pcb")], check=False, capture_output=True)
    return [v["type"] for v in json.loads(report.read_text())["schematic_parity"]]


def test_a_board_only_rebuild_keeps_the_names_of_the_sheet(tmp_path):
    _build(_switch(), tmp_path)
    record = json.loads((tmp_path / "p.kicad_mcp.board.json").read_text())
    assert record["net_names"]
    spec = _switch()
    spec["parts"][0]["pcb_at_mm"] = [120, 60]
    for schematic in (False, True):
        r = _build(spec, tmp_path, schematic=schematic)
        assert _disagreements(tmp_path) == []
        assert not (r.get("netlist_partition") or {}).get("renamed")
        now = json.loads((tmp_path / "p.kicad_mcp.board.json").read_text())
        assert now["net_names"] == record["net_names"]


# --- pads nobody mentions ----------------------------------------------------------

def test_the_pads_a_box_does_not_show_are_named(tmp_path):
    spec = _divider()
    spec["parts"].append({"ref": "U1", "value": "MCU", "footprint":
                          "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm",
                          "symbol": "Connector_Generic:Conn_01x08"})
    for name, pad in (("+5V", "1"), ("HALF", "2"), ("GND", "8")):
        next(n for n in spec["nets"] if n["name"] == name)["nodes"].append(["U1", pad])
    r = _build(spec, tmp_path)
    assert r["sheet_layout"]["hidden_pads"] == {"U1": ["3", "4", "5", "6", "7"]}
    assert any("pads 3, 4, 5, 6, 7" in w for w in r["warnings"])


# --- one value changed ---------------------------------------------------------------

def test_a_changed_value_does_not_change_the_engine(tmp_path):
    """A capacitor of 1uF went to the search engine because one net name touched a pin number."""
    spec = _op_amps(1)
    spec["parts"][3]["value"] = "1uF"
    r = _build(spec, tmp_path)
    assert r["sheet_layout"]["drawn_by"] == "rule", r["sheet_layout"]
    assert text_overlaps(tmp_path / "p.kicad_sch") == []


def test_reuse_schematic_draws_a_changed_circuit_by_the_same_engine(tmp_path):
    """``reuse_schematic=True`` once gave a changed circuit to the search engine, which kept the
    places of the rule-drawn sheet and joined two nets."""
    spec = circuit("opamp_noninv_filter")
    first = _build(spec, tmp_path)
    kept = _build(spec, tmp_path, reuse_schematic=True)
    assert kept["schematic_reused"]["schematic_reused"] is True
    assert kept["sheet_layout"]["drawn_by"] == first["sheet_layout"]["drawn_by"] == "rule"
    spec["parts"][1]["value"] = "47k"
    redrawn = _build(spec, tmp_path, reuse_schematic=True)
    assert redrawn["schematic_reused"]["schematic_reused"] is False
    assert "netlist changed" in redrawn["schematic_reused"]["reason"]
    assert redrawn["sheet_layout"]["drawn_by"] == "rule"
    assert redrawn["netlist_partition"]["ok"] is True


# --- a sheet whose parts are joined by a bus ---------------------------------------------------


@pytest.mark.parametrize(("ref", "dx", "dy"), [("J1", 5.08, 2.54), ("J2", -7.62, -7.62)])
def test_a_header_on_a_bus_that_was_moved_by_hand_stays_there(tmp_path, ref, dx, dy):
    """The rebuild put it back, or drew the sheet by the other engine and refused that one."""
    order = [6, 11, 0, 9, 4, 13, 2, 7, 12, 1, 10, 5, 3, 8]
    spec = {"parts": [{"ref": r, "value": r, "kind": "connector",
                       "symbol": "Connector_Generic:Conn_01x16", "footprint":
                       "Connector_PinHeader_2.54mm:PinHeader_1x16_P2.54mm_Vertical"}
                      for r in ("J1", "J2")],
            "nets": [{"name": "GND", "nodes": [["J1", "1"], ["J2", "1"]]},
                     {"name": "+5V", "nodes": [["J1", "2"], ["J2", "2"]]},
                     *({"name": f"{word}_LINE",
                        "nodes": [["J1", str(i + 3)], ["J2", str(order[i] + 3)]]}
                       for i, word in enumerate(("ANT", "BEE", "CUP", "DOG", "EEL", "FOX", "GNU",
                                                 "HEN", "IBIS", "JAY", "KEA", "LYNX", "MOLE",
                                                 "NEWT")))]}
    spec = nobody_named(spec, [n["name"] for n in spec["nets"][2:]], "J3")
    for part in spec["parts"]:      # one sheet: a spec that names a sheet on some parts only
        part.pop("sheet", None)     # is drawn as a hierarchy since #767
    _build(copy.deepcopy(spec), tmp_path)
    sch = tmp_path / "p.kicad_sch"
    assert sch.read_text().count("(bus_entry") == 42
    to = _move(sch, ref, dx, dy)
    before = _places(tmp_path)
    r = _build(copy.deepcopy(spec), tmp_path)
    block = r["sheet_layout"]
    assert block["drawn_by"] == "rule", block
    assert len(block["hand_placed"]) == 1  # of two parts either has moved against the other
    assert before[ref] == to
    assert _places(tmp_path) == before
    assert r["netlist_partition"]["ok"], r["netlist_partition"]
    assert sch.read_text().count("(bus_entry") == 42
    assert not _erc(tmp_path, sch.read_text())
