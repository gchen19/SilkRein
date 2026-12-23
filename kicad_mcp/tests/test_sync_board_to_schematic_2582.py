"""SR-2582 — ``sync_board_to_schematic`` as an MCP tool: a schematic edited outside
``build_project`` reaches the board, with a DRC delta, and never over the saved
file unasked.

Three layers, cheapest first:

* the pure text pass (no kicad-cli) on SR-1905's one-board-two-dialects pair —
  our emitter's ``(net N "name")`` table and KiCad 10's table-less names: a
  whole-net rename carries tracks, vias and zones; a merge collapses ids; a
  split changes pads only; the refusals name the reference;
* the oracle (kicad-cli) on a built fixture and on a COPY of ``solar_charger``:
  after a schematic net rename ``--schematic-parity`` has no ``net_conflict``,
  a no-op is byte-identical with an empty delta, routed copper follows a
  rename (no new violation, no new unconnected item);
* the MCP seam: the registered tool, by name, through the server.
"""
from __future__ import annotations

import asyncio
import json
import re
import shutil
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from kicad_mcp.authoring.pcb import board_schematic_sync as bss
from kicad_mcp.authoring.pcb import schematic_parity_sync as sps

REPO = Path(__file__).resolve().parents[2]
SOLAR = REPO / "solar_charger"
DATA = Path(__file__).parent / "datasets" / "net_dialects_1905"
EMITTED = DATA / "boxed_pad_routed.emitted.kicad_pcb"
KICAD10 = DATA / "boxed_pad_routed.kicad10.kicad_pcb"
PAIR = pytest.mark.parametrize("pcb", [EMITTED, KICAD10], ids=["emitted", "kicad10"])
needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None,
                               reason="kicad-cli not on PATH")


# --- the pure pass, both dialects ----------------------------------------------

def _pins(text: str) -> dict:
    """The board's own pad nets as a schematic would give them: in sync."""
    return {k: next(iter(v)) for k, v in sps.read_board_pad_nets(text).items()}


def _netlist(pin_nets: dict, **comps) -> dict:
    refs = {r for r, _ in pin_nets}
    return {"identity": {"fields": {}, "single_pin_nets": {}, "pin_nets": pin_nets},
            "comps": {r: {"value": None, "footprint": "", "sheet": None, "attrs": {},
                          **comps.get(r, {})} for r in refs},
            "duplicates": []}


def _copper_nets(text: str) -> list[str]:
    """Net NAME of every segment / via / zone, whichever dialect."""
    table = {m.group(1): m.group(2) for m in re.finditer(r'^\t\(net (\d+) "([^"]*)"\)$',
                                                         text, re.MULTILINE)}
    out = []
    for m in re.finditer(r"^\t\((segment|via|zone)\b", text, re.MULTILINE):
        block = text[m.start() + 1:sps._block_end(text, m.start() + 1)]
        net = re.search(r'\(net (?:(\d+)|"([^"]*)")\)', block)
        out.append(table[net.group(1)] if net.group(1) else net.group(2))
    return sorted(out)


@PAIR
def test_a_board_in_sync_is_returned_as_the_same_object(pcb):
    text = pcb.read_text()
    new, report = bss.sync_text(text, _netlist(_pins(text)))
    assert new is text
    assert report == {"fields_added": 0, "fields_updated": [], "attrs_updated": [],
                      "nets_renamed": [],
                      "nets_merged": [], "pads_named": [], "pads_renetted": [],
                      "extra_footprints": [], "footprint_mismatch": []}


@PAIR
def test_a_renamed_net_takes_its_tracks_vias_and_zones_with_it(pcb):
    text = pcb.read_text()
    before = _copper_nets(text)
    pins = {k: {"Y": "Y_NEW", "W": "W_NEW"}.get(v, v) for k, v in _pins(text).items()}
    new, report = bss.sync_text(text, _netlist(pins))
    assert report["nets_renamed"] == [{"from": "W", "to": "W_NEW", "pads": 2},
                                      {"from": "Y", "to": "Y_NEW", "pads": 2}]
    assert report["pads_renetted"] == [] and report["nets_merged"] == []
    assert _pins(new) == pins
    assert _copper_nets(new) == sorted(
        {"Y": "Y_NEW", "W": "W_NEW"}.get(n, n) for n in before)
    assert '"Y"' not in new and '"W"' not in new
    # nothing else moved: same length change as the names account for
    assert new.count("Y_NEW") == text.count('"Y"')


@PAIR
def test_two_swapped_names_swap_and_do_not_merge(pcb):
    text = pcb.read_text()
    swap = {"Y": "Z", "Z": "Y"}
    pins = {k: swap.get(v, v) for k, v in _pins(text).items()}
    new, report = bss.sync_text(text, _netlist(pins))
    assert {(r["from"], r["to"]) for r in report["nets_renamed"]} == {("Y", "Z"), ("Z", "Y")}
    assert report["nets_merged"] == []
    assert _pins(new) == pins
    assert _copper_nets(new) == sorted(swap.get(n, n) for n in _copper_nets(text))


@PAIR
def test_a_net_merged_into_another_collapses_onto_it(pcb):
    text = pcb.read_text()
    pins = {k: ("Y" if v == "Z" else v) for k, v in _pins(text).items()}
    new, report = bss.sync_text(text, _netlist(pins))
    assert report["nets_merged"] == [{"from": "Z", "into": "Y", "pads": 2}]
    assert report["nets_renamed"] == [] and report["pads_renetted"] == []
    assert _pins(new) == pins
    assert "Z" not in _copper_nets(new)
    assert len(re.findall(r'^\t\(net \d+ "Y"\)$', new, re.MULTILINE)) <= 1   # one row


@PAIR
def test_a_split_changes_pads_only_and_warns_that_copper_stayed(pcb, tmp_path):
    text = pcb.read_text()
    pins = _pins(text)
    pad = next(k for k, v in sorted(pins.items()) if v == "Y")
    pins[pad] = "Y_HALF"
    new, report = bss.sync_text(text, _netlist(pins))
    assert report["nets_renamed"] == [] and report["nets_merged"] == []
    assert report["pads_renetted"] == [{"pad": ".".join(pad), "from": "Y", "to": "Y_HALF"}]
    assert _pins(new) == pins
    assert _copper_nets(new) == _copper_nets(text)          # the tracks did not follow
    warn = bss.sync_warnings(report, {"renamed": []}, tmp_path / "b.kicad_pcb")
    assert len(warn) == 1 and "NOT" in warn[0] and "drc_delta" in warn[0]


@PAIR
def test_a_netless_pad_is_named(pcb):
    text = pcb.read_text()
    pins = _pins(text)
    pad = next(k for k, v in sorted(pins.items()) if v == "W")
    blanked, _ = bss.sync_text(text, _netlist({**pins, pad: "ONLY_HERE"}))
    stripped = re.sub(r'\n?\s*\(net (?:\d+ )?"ONLY_HERE"\)(?=\s*\n?\s*[()])', "", blanked)
    assert sps.read_board_pad_nets(stripped)[pad] == frozenset({""})
    new, report = bss.sync_text(stripped, _netlist({**pins, pad: "ONLY_HERE"}))
    assert report["pads_named"] == [{"pad": ".".join(pad), "from": "", "to": "ONLY_HERE"}]
    assert _pins(new)[pad] == "ONLY_HERE"


def test_value_and_carried_fields_are_rewritten_missing_ones_added():
    text = EMITTED.read_text()
    pins = _pins(text)
    ref = min(r for r, _ in pins)
    old = re.search(rf'\(property "Reference" "{ref}".*?\(property "Value" "([^"]*)"',
                    text, re.DOTALL).group(1)
    nl = _netlist(pins, **{ref: {"value": 'new "v" (1%)'}})
    nl["identity"]["fields"] = {ref: {"Role": "pullup"}}
    new, report = bss.sync_text(text, nl)
    assert report["fields_updated"] == [
        {"ref": ref, "field": "Value", "from": old, "to": 'new "v" (1%)'}]
    assert report["fields_added"] == 1
    assert '(property "Value" "new \\"v\\" (1%)"' in new and '(property "Role" "pullup"' in new
    again, report = bss.sync_text(new, nl)
    assert again is new and report["fields_added"] == 0 and not report["fields_updated"]


def test_refusals_name_the_reference():
    text = EMITTED.read_text()
    pins = _pins(text)
    with pytest.raises(bss.SyncRefused) as e:
        bss.sync_text(text, _netlist({**pins, ("R77", "1"): "Y", ("C5", "2"): "W"},
                                     R77={"footprint": "Resistor_SMD:R_0402_1005Metric"}))
    assert e.value.kind == "missing_footprint" and e.value.refs == ["C5", "R77"]
    assert "R77 (Resistor_SMD:R_0402_1005Metric)" in str(e.value)
    assert "C5 (no footprint)" in str(e.value)

    dup = _netlist(pins)
    dup["duplicates"] = ["R1"]
    with pytest.raises(bss.SyncRefused) as e:
        bss.sync_text(text, dup)
    assert e.value.kind == "duplicate_reference" and e.value.refs == ["R1"]

    linked = text.replace('(property "Reference" "R1"',
                          '(sheetname "/Power/")\n\t\t(property "Reference" "R1"', 1)
    with pytest.raises(bss.SyncRefused) as e:
        bss.sync_text(linked, _netlist(pins, R1={"sheet": "/Analog/"}))
    assert e.value.kind == "sheet_mismatch" and e.value.refs == ["R1"]
    assert "board /Power/, schematic /Analog/" in str(e.value)
    ok, _ = bss.sync_text(linked, _netlist(pins, R1={"sheet": "/Power/"}))
    assert ok is linked


def test_extra_footprint_and_footprint_mismatch_are_reported_not_refused():
    text = EMITTED.read_text()
    pins = {k: v for k, v in _pins(text).items() if k[0] != "R9"}
    name = re.search(r'\(footprint "([^"]+)"', text).group(1)
    first = re.search(r'\(property "Reference" "([^"]+)"', text).group(1)
    new, report = bss.sync_text(text, _netlist(pins, **{first: {"footprint": "Lib:Other"}}))
    assert new is text and report["extra_footprints"] == ["R9"]
    assert report["footprint_mismatch"] == [
        {"ref": first, "board": name, "schematic": "Lib:Other"}]


def test_read_netlist_escapes_auto_names_and_finds_duplicates():
    root = ET.fromstring(
        '<export><components>'
        '<comp ref="J4"><value>SWD</value><footprint>L:F</footprint>'
        '<fields><field name="Description">d</field><field name="Role">dbg</field></fields>'
        '<sheetpath names="/MCU/" tstamps="/x/"/></comp>'
        '<comp ref="R1"><value>1k</value></comp><comp ref="R1"><value>2k</value></comp>'
        '</components><nets>'
        '<net code="1" name="Net-(J4-SWCLK/TCK)"><node ref="J4" pin="2"/>'
        '<node ref="R1" pin="1"/></net>'
        '<net code="2" name="/MCU/RESET"><node ref="J4" pin="3"/><node ref="R1" pin="2"/></net>'
        '<net code="3" name="unconnected-(J4-A/B-Pad9)"><node ref="J4" pin="9"/></net>'
        '</nets></export>')
    nl = bss.read_netlist(root)
    assert nl["identity"]["pin_nets"] == {
        ("J4", "2"): "Net-(J4-SWCLK{slash}TCK)", ("R1", "1"): "Net-(J4-SWCLK{slash}TCK)",
        ("J4", "3"): "/MCU/RESET", ("R1", "2"): "/MCU/RESET",
        ("J4", "9"): "unconnected-(J4-A{slash}B-Pad9)"}
    assert nl["comps"]["J4"] == {"value": "SWD", "footprint": "L:F", "sheet": "/MCU/",
                                 "attrs": {"Description": "d"}}
    assert nl["identity"]["fields"] == {"J4": {"Role": "dbg"}}
    assert nl["duplicates"] == ["R1"]


def test_drc_delta_counts_and_names_what_came_and_went():
    def item(t, d, *pads):
        return {"type": t, "description": d, "severity": "error",
                "items": [{"description": p, "uuid": p} for p in pads]}
    before = {"violations": [item("clearance", "c", "a", "b")], "unconnected_items": [],
              "schematic_parity": [item("net_conflict", "Pad net (A) ...", "Pad 1 of R1"),
                                   item("net_conflict", "Pad net (A) ...", "Pad 1 of R2")]}
    after = {"violations": [item("clearance", "c", "b", "a"),
                            item("shorting_items", "s", "t1", "t2")],
             "unconnected_items": [], "schematic_parity": []}
    d = bss.drc_delta(before, after)
    assert d["by_kind"]["violations"]["net"] == 1
    assert [i["type"] for i in d["by_kind"]["violations"]["added"]] == ["shorting_items"]
    assert d["by_kind"]["violations"]["removed"] == []
    assert d["by_kind"]["schematic_parity"] == {
        "before_count": 2, "after_count": 0, "net": -2, "added": [],
        "removed": before["schematic_parity"]}
    assert d["totals"] == {"before": 3, "after": 2, "net": -1}
    same = bss.drc_delta(before, before)
    assert same["totals"]["net"] == 0
    assert not any(k["added"] or k["removed"] for k in same["by_kind"].values())


# --- the oracle: a built fixture -------------------------------------------------

@pytest.fixture(scope="module")
def built(tmp_path_factory) -> Path:
    from kicad_mcp.authoring import project_builder as pb
    from kicad_mcp.authoring.sch_gd.verification.golden import load_spec
    d = tmp_path_factory.mktemp("built_2582")
    # the search engine gives the board the spec's net names (a rule-drawn sheet: "/V_IN")
    res = pb.build_project(load_spec("rc_lowpass"), d, project_name="p", sheet_layout="search")
    assert res["netlist_partition"]["ok"] is True
    return d


def _copy(built: Path, tmp_path: Path) -> Path:
    d = tmp_path / "proj"
    shutil.copytree(built, d)
    return d / "p.kicad_pcb"


def _parity(pcb: Path, tmp: Path) -> list[dict]:
    from kicad_mcp.cli import KiCadCli
    rep = KiCadCli().drc(pcb, report_path=tmp / "oracle.json", schematic_parity=True).report
    return (rep or {}).get("schematic_parity") or []


def _sch_edit(pcb: Path, old: str, new: str) -> None:
    sch = pcb.with_suffix(".kicad_sch")
    text = sch.read_text()
    assert old in text
    sch.write_text(text.replace(old, new))


@needs_cli
def test_a_no_op_sync_is_byte_identical_with_an_empty_delta(built, tmp_path):
    pcb = _copy(built, tmp_path)
    before = pcb.read_bytes()
    out = tmp_path / "out" / "p.kicad_pcb"
    r = bss.sync_board_file(pcb, out_pcb=out)
    assert r["ok"] and r["changed"] is False and r["written"] == str(out)
    assert out.read_bytes() == before == pcb.read_bytes()
    assert not any(v for v in r["sync"].values())
    assert r["net_names"]["renamed"] == [] and r["warnings"] == []
    assert r["drc_delta"]["totals"]["net"] == 0
    assert not any(k["added"] or k["removed"] for k in r["drc_delta"]["by_kind"].values())
    r = bss.sync_board_file(pcb, in_place=True)
    assert r["changed"] is False and pcb.read_bytes() == before
    assert sorted(p.name for p in pcb.parent.iterdir()) == sorted(
        p.name for p in built.iterdir())                    # nothing left behind


@needs_cli
def test_a_renamed_schematic_net_reaches_the_board_and_parity_agrees(built, tmp_path):
    pcb = _copy(built, tmp_path)
    _sch_edit(pcb, '"V_IN"', '"VIN_RENAMED"')
    conflicts = [i for i in _parity(pcb, tmp_path) if i["type"] == "net_conflict"]
    assert len(conflicts) == 1 and "VIN_RENAMED" in conflicts[0]["description"]
    saved = pcb.read_bytes()

    dry = bss.sync_board_file(pcb)                          # neither out_pcb nor in_place
    assert dry["ok"] and dry["changed"] and dry["written"] is None
    assert pcb.read_bytes() == saved
    assert dry["sync"]["nets_renamed"] == [{"from": "V_IN", "to": "VIN_RENAMED", "pads": 1}]

    r = bss.sync_board_file(pcb, in_place=True)
    assert r["ok"] and r["written"] == str(pcb) and pcb.read_bytes() != saved
    assert r["sync"] == dry["sync"] and r["net_names"]["renamed"] == []
    par = r["drc_delta"]["by_kind"]["schematic_parity"]
    assert par["before_count"] == 1 and par["after_count"] == 0
    assert [i["type"] for i in par["removed"]] == ["net_conflict"] and par["added"] == []
    for kind in ("violations", "unconnected_items"):
        assert r["drc_delta"]["by_kind"][kind]["net"] == 0
    # the independent oracle, on the file as written, beside its schematic
    assert not [i for i in _parity(pcb, tmp_path) if i["type"] == "net_conflict"]
    assert '"V_IN"' not in pcb.read_text()


@needs_cli
def test_a_changed_value_reaches_the_footprint(built, tmp_path):
    pcb = _copy(built, tmp_path)
    _sch_edit(pcb, '(property "Value" "1k"', '(property "Value" "2k2"')
    assert any("Value" in i["description"] for i in _parity(pcb, tmp_path))
    out = tmp_path / "o.kicad_pcb"
    r = bss.sync_board_file(pcb, out_pcb=out)
    assert r["sync"]["fields_updated"] == [
        {"ref": "R1", "field": "Value", "from": "1k", "to": "2k2"}]
    assert r["drc_delta"]["by_kind"]["schematic_parity"]["after_count"] == 0
    assert '(property "Value" "2k2"' in out.read_text()
    assert '(property "Value" "1k"' in pcb.read_text()      # the input is untouched


@needs_cli
def test_a_part_with_no_footprint_refuses_by_reference(built, tmp_path):
    pcb = _copy(built, tmp_path)
    text = pcb.read_text()
    at = text.index('(property "Reference" "R1"')
    start = text.rindex("\n\t(footprint ", 0, at) + 2
    pcb.write_text(text[:start - 1] + text[sps._block_end(text, start):])
    saved = pcb.read_bytes()
    r = bss.sync_board_file(pcb, in_place=True)
    assert r["ok"] is False and r["refused"] == "missing_footprint" and r["refs"] == ["R1"]
    assert "R1 (Resistor_SMD:R_0402_1005Metric)" in r["reason"]
    assert r["written"] is None and pcb.read_bytes() == saved and "drc_delta" not in r


def test_argument_refusals_write_nothing(tmp_path):
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text("(kicad_pcb)")
    assert bss.sync_board_file(pcb)["refused"] == "no_schematic"
    assert bss.sync_board_file(tmp_path / "x.kicad_pcb")["refused"] == "no_board"
    r = bss.sync_board_file(pcb, out_pcb=tmp_path / "o.kicad_pcb", in_place=True)
    assert r["refused"] == "arguments" and not (tmp_path / "o.kicad_pcb").exists()
    assert bss.sync_board_file(pcb, out_pcb=pcb)["refused"] == "arguments"


def test_a_sheet_that_cannot_be_staged_refuses_rather_than_ship_ungraded(tmp_path):
    root = tmp_path / "p" / "p.kicad_sch"
    root.parent.mkdir()
    root.write_text('(kicad_sch (sheet (property "Sheetfile" "../out.kicad_sch")))')
    (tmp_path / "out.kicad_sch").write_text("(kicad_sch)")
    with pytest.raises(bss.SyncRefused) as e:
        bss._sheet_files(root)
    assert e.value.kind == "unverifiable" and "out.kicad_sch" in str(e.value)
    root.write_text('(kicad_sch (sheet (property "Sheetfile" "sub/a.kicad_sch")))')
    with pytest.raises(bss.SyncRefused, match=re.escape("sub/a.kicad_sch")):
        bss._sheet_files(root)
    (root.parent / "sub").mkdir()
    (root.parent / "sub" / "a.kicad_sch").write_text("(kicad_sch)")
    assert bss._sheet_files(root) == [Path("p.kicad_sch"), Path("sub/a.kicad_sch")]


@needs_cli
def test_a_build_whose_labels_were_left_local_is_brought_back_into_parity(tmp_path):
    """SR-1974's renamed build (``single_sheet_global_labels=False``: the schematic
    says ``/V_IN`` and ``Net-(…)``, the board the spec's names) is the case this
    tool exists for — the build reports it, the sync carries it."""
    from kicad_mcp.authoring import project_builder as pb
    from kicad_mcp.authoring.sch_gd.verification.golden import load_spec
    res = pb.build_project(load_spec("rc_lowpass"), tmp_path / "p", project_name="p",
                           single_sheet_global_labels=False)
    assert res["netlist_partition"]["renamed"]
    pcb = Path(res["files"]["pcb"])
    assert [i for i in _parity(pcb, tmp_path) if i["type"] == "net_conflict"]
    r = bss.sync_board_file(pcb, in_place=True)
    assert r["ok"] and ("V_IN", "/V_IN") in {
        (n["from"], n["to"]) for n in r["sync"]["nets_renamed"]}
    assert r["net_names"]["renamed"] == []
    assert not [i for i in _parity(pcb, tmp_path) if i["type"] == "net_conflict"]


# --- the oracle: solar_charger (hierarchical, routed, zones) ---------------------

def _solar_copy(tmp_path: Path) -> Path:
    d = tmp_path / "solar"
    d.mkdir()
    for f in [*SOLAR.glob("*.kicad_sch"), SOLAR / "solar_charger.kicad_pro",
              SOLAR / "solar_charger.kicad_pcb"]:
        shutil.copy(f, d / f.name)
    return d / "solar_charger.kicad_pcb"


@needs_cli
def test_solar_charger_rename_carries_routed_copper_and_a_second_sync_is_a_no_op(tmp_path):
    pcb = _solar_copy(tmp_path)
    for f in pcb.parent.glob("*.kicad_sch"):
        f.write_text(f.read_text().replace('"BQ25622_PG"', '"CHG_PGOOD"'))
    r = bss.sync_board_file(pcb, in_place=True)
    assert r["ok"] and r["changed"]
    assert {"from": "BQ25622_PG", "to": "CHG_PGOOD", "pads": 4} in r["sync"]["nets_renamed"]
    assert r["sync"]["pads_renetted"] == [] and r["net_names"]["renamed"] == []
    assert r["net_names"]["pins_compared"] == 399
    by = r["drc_delta"]["by_kind"]
    # routed copper followed the rename: no violation or open came or went
    for kind in ("violations", "unconnected_items"):
        assert by[kind]["net"] == 0 and not by[kind]["added"] and not by[kind]["removed"]
    assert not [i for i in r["drc_after"]["schematic_parity"] if i["type"] == "net_conflict"]
    assert len([i for i in r["drc_before"]["schematic_parity"]
                if i["type"] == "net_conflict"]) == 4
    assert by["schematic_parity"]["after_count"] < by["schematic_parity"]["before_count"]
    text = pcb.read_text()
    assert "BQ25622_PG" not in text and "{slash}" in text   # KiCad's escape is kept

    synced = pcb.read_bytes()
    again = bss.sync_board_file(pcb, in_place=True)
    assert again["changed"] is False and pcb.read_bytes() == synced
    assert again["drc_delta"]["totals"]["net"] == 0


@needs_cli
def test_solar_charger_sheet_mismatch_refuses_by_reference(tmp_path):
    pcb = _solar_copy(tmp_path)
    text = pcb.read_text()
    at = text.index('(property "Reference" "C1"\n')
    start = text.rindex("\n\t(footprint ", 0, at) + 2
    block = text[start:sps._block_end(text, start)]
    assert '(sheetname "/charge_and_usb_pd/")' in block
    pcb.write_text(text.replace(block, block.replace(
        '(sheetname "/charge_and_usb_pd/")', '(sheetname "/Elsewhere/")')))
    saved = pcb.read_bytes()
    r = bss.sync_board_file(pcb, in_place=True, verify=False)
    assert r["ok"] is False and r["refused"] == "sheet_mismatch" and r["refs"] == ["C1"]
    assert "C1 (board /Elsewhere/, schematic /charge_and_usb_pd/)" in r["reason"]
    assert pcb.read_bytes() == saved


# --- the MCP seam ----------------------------------------------------------------

def test_server_registers_the_tool_and_groups_it():
    import kicad_mcp.server as S
    tools = {t.name: t for t in asyncio.run(S.mcp.list_tools())}
    tool = tools["sync_board_to_schematic"]
    for word in ("drc_delta", "schematic_parity", "in_place", "out_pcb",
                 "missing_footprint", "sheet_mismatch", "dry run"):
        assert word in (tool.description or "")
    assert tool.inputSchema["required"] == ["pcb_path"]
    groups = json.loads((REPO / "evals" / "tool_groups.json").read_text())["groups"]
    assert "sync_board_to_schematic" in groups["refine_repair"]["tools"]


@needs_cli
def test_sync_through_the_mcp_server(built, tmp_path, monkeypatch):
    import kicad_mcp.server as S
    from kicad_mcp import workspace
    pcb = _copy(built, tmp_path)
    _sch_edit(pcb, '"V_IN"', '"VIN_RENAMED"')
    saved = pcb.read_bytes()
    out = tmp_path / "proj" / "synced" / "p.kicad_pcb"
    res = asyncio.run(S.mcp._tool_manager.call_tool(
        "sync_board_to_schematic", {"pcb_path": str(pcb), "out_pcb": str(out)}))
    assert res["ok"] and res["written"] == str(out) and pcb.read_bytes() == saved
    assert res["sync"]["nets_renamed"][0]["to"] == "VIN_RENAMED"
    assert res["drc_delta"]["by_kind"]["schematic_parity"]["net"] == -1
    json.dumps(res)                                         # plain JSON
    assert sps.read_board_pad_nets(out.read_text())[("R1", "1")] == frozenset({"VIN_RENAMED"})

    monkeypatch.setenv(workspace.ENV_VAR, str(tmp_path / "proj"))
    res = asyncio.run(S.mcp._tool_manager.call_tool(
        "sync_board_to_schematic",
        {"pcb_path": str(pcb), "out_pcb": str(tmp_path / "escaped.kicad_pcb")}))
    assert res["ok"] is False and "escapes" in res["reason"]
    assert not (tmp_path / "escaped.kicad_pcb").exists()


@needs_cli
def test_a_board_with_no_rules_to_grade_under_is_refused_before_the_write(built, tmp_path):
    import kicad_mcp.server as S
    pcb = _copy(built, tmp_path)
    _sch_edit(pcb, '"V_IN"', '"VIN_RENAMED"')
    pcb.with_suffix(".kicad_pro").unlink()
    saved = pcb.read_bytes()
    res = asyncio.run(S.mcp._tool_manager.call_tool(
        "sync_board_to_schematic", {"pcb_path": str(pcb), "in_place": True}))
    assert res["ok"] is False and res["error"] == "detached_board"
    assert pcb.read_bytes() == saved
