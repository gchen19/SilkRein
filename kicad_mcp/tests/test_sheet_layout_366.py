"""#366 — ``build_project(sheet_layout=...)``: which engine draws a single sheet, and why.

* who draws: the rule layout only where nothing the user fixed would be lost, and the result
  says which engine it was and why;
* what ships: a rule-drawn sheet carries all that a searched one does, passes every check, and
  its names agree with the board, which is the same board otherwise;
* what is left out: a sheet that fails a check, raises or gets no time is the search engine's
  sheet, byte for byte, and never costs the build. A sheet whose time runs out part-way ships as
  it is then (``test_rule_layout_time_366.py``, also for a build asked to stop);
* edits: a part moved by hand on a rule-drawn sheet stays there.
"""
from __future__ import annotations

import copy
import dataclasses
import inspect
import json
import re
import subprocess
from pathlib import Path

import pytest
from silkrein.authoring.authoring import project_builder, rule_sheet_stage, sheet_layout
from silkrein.authoring.authoring.build_checks import schematic_erc
from silkrein.authoring.authoring.project_builder_options import _BuildOptions
from silkrein.authoring.authoring.unread_sheets import UnreadSheets
from silkrein.core import build_status
from silkrein.core.cli import KiCadCli
from silkrein.parts.authoring.stock_symbols import stock_index
from silkrein.schematic.authoring.lockfile import (
    extract_part_positions,
    extract_unit_poses,
    lock_path_for,
)
from silkrein.schematic.authoring.rule_layout import MAX_PARTS, held
from silkrein.schematic.authoring.sch import rule_bridge

DATASETS = Path(__file__).parent / "datasets"
R0402, C0402 = "Resistor_SMD:R_0402_1005Metric", "Capacitor_SMD:C_0402_1005Metric"
SOT23 = "Package_TO_SOT_SMD:SOT-23"


@pytest.fixture(scope="module", autouse=True)
def _needs_kicad():
    try:
        KiCadCli()
    except FileNotFoundError:
        pytest.skip("kicad-cli is not installed")
    if "Transistor_FET:2N7002" not in stock_index():
        pytest.skip("KiCad's symbol libraries are not installed")


def _switch() -> dict:
    """A 2N7002 drawn on a header strip, switching an LED: seven parts, no pose."""
    return {
        "metadata": {"title": "Low side switch", "rev": "B"},
        "parts": [
            {"ref": "J1", "value": "IN", "symbol": "Connector_Generic:Conn_01x03",
             "footprint": "Connector_PinHeader_2.54mm:PinHeader_1x03_P2.54mm_Vertical"},
            {"ref": "Q1", "value": "2N7002", "symbol": "Connector_Generic:Conn_01x03",
             "footprint": SOT23, "mpn": "2N7002-7-F", "manufacturer": "Diodes"},
            {"ref": "Rg", "value": "100", "symbol": "Device:R", "footprint": R0402},
            {"ref": "Rpd", "value": "100k", "symbol": "Device:R", "footprint": R0402,
             "dnp": True, "purpose": "Holds the gate down in reset."},
            {"ref": "Rs", "value": "330", "symbol": "Device:R", "footprint": R0402},
            {"ref": "D1", "value": "RED", "symbol": "Device:LED",
             "footprint": "LED_SMD:LED_0603_1608Metric"},
            {"ref": "C1", "value": "100nF", "symbol": "Device:C", "footprint": C0402}],
        "nets": [
            {"name": "+5V", "nodes": [["J1", "1"], ["Rs", "1"], ["C1", "1"]]},
            {"name": "GND", "nodes": [["J1", "3"], ["Q1", "2"], ["Rpd", "2"], ["C1", "2"]]},
            {"name": "DRIVE", "nodes": [["J1", "2"], ["Rg", "1"]]},
            {"name": "GATE", "nodes": [["Rg", "2"], ["Rpd", "1"], ["Q1", "1"]]},
            {"name": "LOAD", "nodes": [["Rs", "2"], ["D1", "2"]]},
            {"name": "DRAIN", "nodes": [["D1", "1"], ["Q1", "3"]]}]}


def _divider() -> dict:
    """Three parts: what the search engine draws in a second or two."""
    return {"parts": [
        {"ref": "J1", "value": "IN", "symbol": "Connector_Generic:Conn_01x03",
         "footprint": "Connector_PinHeader_2.54mm:PinHeader_1x03_P2.54mm_Vertical"},
        {"ref": "R1", "value": "10k", "symbol": "Device:R", "footprint": R0402},
        {"ref": "R2", "value": "10k", "symbol": "Device:R", "footprint": R0402}],
        "nets": [{"name": "+5V", "nodes": [["J1", "1"], ["R1", "1"]]},
                 {"name": "GND", "nodes": [["J1", "3"], ["R2", "2"]]},
                 {"name": "HALF", "nodes": [["J1", "2"], ["R1", "2"], ["R2", "1"]]}]}


def _build(spec: dict, out: Path, **kw) -> dict:
    return project_builder.build_project(copy.deepcopy(spec), out, project_name="p", **kw)


def _sheet(out: Path) -> str:
    return (out / "p.kicad_sch").read_text()


@pytest.fixture(scope="module")
def switch(tmp_path_factory):
    out = tmp_path_factory.mktemp("switch")
    return _build(_switch(), out), out


@pytest.fixture(scope="module")
def searched(tmp_path_factory):
    out = tmp_path_factory.mktemp("searched")
    return _build(_divider(), out, sheet_layout="search"), out


# --- one option, one default --------------------------------------------------


def test_the_option_has_one_default_everywhere():
    from silkrein.server.tools import authoring
    library = inspect.signature(project_builder.build_project).parameters["sheet_layout"].default
    tool = inspect.signature(authoring.build_project).parameters["sheet_layout"].default
    fields = {f.name: f.default for f in dataclasses.fields(_BuildOptions)}
    assert library == tool == fields["sheet_layout"] == "auto"
    assert MAX_PARTS == 25  # the owner's decision of 2026-12-29 (#1006)


def test_another_word_is_refused(tmp_path):
    with pytest.raises(ValueError, match="sheet_layout must be one of"):
        _build(_divider(), tmp_path, sheet_layout="rules")
    assert not list(tmp_path.iterdir())


# --- who draws ----------------------------------------------------------------


def _posed(key, value) -> dict:
    spec = _divider()
    spec["parts"][1][key] = value
    return spec


@pytest.mark.parametrize(("spec", "options", "reason"), [
    (_divider(), {}, ""),
    (_posed("pcb_at_mm", [120.0, 60.0]), {}, ""),                    # poses the board alone
    (_divider(), {"sheet_layout": "search"}, "sheet_layout='search'"),
    (_posed("sch_at_mm", [100.0, 60.0]), {}, "the spec places R1"),
    (_posed("sch_at_mm", [100.0, 60.0]), {"sheet_layout": "rule"}, "the spec places R1"),
    (_posed("sch_rotation_deg", 90), {}, "the spec places R1"),
    (_posed("at_mm", [100.0, 60.0]), {}, ""),                        # so does the legacy key
    (_posed("rotation_deg", 90), {}, ""),
    ({**_divider(), "draw": {"blocks": []}}, {}, "'draw' block"),
    (_divider(), {"sch_gd_levers": {"compact": True}}, "sch_gd_levers"),
    (_divider(), {"sch_gd_levers": {}}, "sch_gd_levers"),            # "no lever" is a choice too
    (_divider(), {"lever_budget_seconds": 5.0}, "lever_budget_seconds"),
    (_divider(), {"reuse_schematic": True}, ""),                     # "keep it" names no engine
    (_divider(), {"reuse_schematic": "search"}, "reuse_schematic is 'search'"),
    (_divider(), {"single_sheet_global_labels": "all"}, "single_sheet_global_labels"),
])
def test_what_the_user_fixed_goes_to_the_search_engine(tmp_path, spec, options, reason):
    got = sheet_layout.why_not(_BuildOptions(**options), spec, tmp_path / "p.kicad_sch")
    assert (got == "") if reason == "" else (reason in got), got


def _styled() -> dict:
    spec = _divider()
    spec["nets"][2]["net_style"] = "local"
    return spec


def _not_followed(r: dict) -> list[str]:
    return [w for w in r.get("warnings") or () if "sheet_layout='rule' was not followed" in w]


@pytest.mark.parametrize(("spec", "options", "reason"), [
    ({**_divider(), "clusters": [{"name": "all", "parts": ["J1", "R1", "R2"]}]}, {},
     "'clusters' block"),
    ({**_divider(), "draw": [{"anchor": "J1.2", "chain": [{"gap_mm": 7.62}, {"series": "R1"}]}]},
     {}, "'draw' block"),
    (_posed("sch_at_mm", [101.6, 63.5]), {}, "the spec places R1"),
    (_styled(), {}, "net_style"),
    (_divider(), {"sch_gd_levers": {}}, "sch_gd_levers"),
    (_divider(), {"seeded": True}, "wire_through_body x1"),          # drawn by rule, and dropped
])
def test_a_rule_layout_that_was_asked_for_and_not_used_is_a_warning(
        tmp_path, monkeypatch, spec, options, reason):
    """#1172: only a block of the result said so, after a search nobody had asked for."""
    options = dict(options)
    if options.pop("seeded", False):
        monkeypatch.setattr(rule_bridge, "draw_sheet", _with_fault)
    r = _build(spec, tmp_path, sheet_layout="rule", **options)
    assert r["sheet_layout"]["drawn_by"] == "search"
    (said,) = _not_followed(r)
    assert reason in said, said


def test_no_such_warning_when_it_was_followed_or_not_asked_for(tmp_path):
    r = _build(_divider(), tmp_path / "rule", sheet_layout="rule")
    assert (r["sheet_layout"]["drawn_by"], _not_followed(r)) == ("rule", [])
    r = _build(_styled(), tmp_path / "auto")
    assert (r["sheet_layout"]["drawn_by"], _not_followed(r)) == ("search", [])


@pytest.mark.parametrize("name", ["dual_ldo_power_tree", "mosfet_gate_drive"])
def test_the_owners_circuits_are_drawn_by_rule_as_their_files_stand(tmp_path, name):
    """Their ``at_mm`` places the parts on the board, and no part on the sheet."""
    folder = Path(__file__).parent / "datasets" / "hand_authored_references" / name
    r = _build(json.loads((folder / "spec.json").read_text()), tmp_path,
               strict_footprints=False)          # they name packages, not library footprints
    assert r["sheet_layout"]["drawn_by"] == "rule", r["sheet_layout"]["reason"]
    assert r["sheet_layout"]["rules_missed"] == []
    assert "place the parts on the board alone" in r["sheet_layout"]["reason"]


def test_naming_the_engine_is_a_choice(tmp_path):
    r = _build(_divider(), tmp_path, engine="sch_gd")
    assert (r["sheet_layout"]["drawn_by"], r["engine"]) == ("search", "sch_gd")
    r = _build(_divider(), tmp_path / "rule", engine="sch_gd", sheet_layout="rule")
    assert r["sheet_layout"]["drawn_by"] == "rule"


def test_the_part_limit_holds_under_auto_alone(tmp_path):
    spec = _divider()
    more = [{"ref": f"C{i}", "value": "1uF", "footprint": C0402} for i in range(1, MAX_PARTS)]
    spec["parts"] += more[:MAX_PARTS - len(spec["parts"])]
    path = tmp_path / "p.kicad_sch"
    assert sheet_layout.why_not(_BuildOptions(), spec, path) == ""
    spec["parts"].append(more[-1])
    why = sheet_layout.why_not(_BuildOptions(), spec, path)
    assert f"{MAX_PARTS + 1} parts" in why and "sheet_layout='rule'" in why
    assert sheet_layout.why_not(_BuildOptions(sheet_layout="rule"), spec, path) == ""


def test_a_hierarchy_stays_with_the_search_engine(tmp_path):
    r = _build(json.loads((DATASETS / "cross_sheet/two_sheet_signal_clean.spec.json").read_text()),
               tmp_path, strict_footprints=False)
    assert r["sheet_layout"] == {
        "asked": "auto", "drawn_by": "search",
        "reason": "the design has 2 sheets; the rule layout draws a single one"}


def _op_amps(gates: int) -> dict:
    """An LM358 with ``gates`` of its two gates in use, each a follower."""
    nodes = [(["J1", str(g)], ["U1", p], ["U1", m], ["U1", o], ["J2", str(g)])
             for g, (p, m, o) in enumerate([("3", "2", "1"), ("5", "6", "7")][:gates], 1)]
    strip = {"symbol": "Connector_Generic:Conn_01x02",
             "footprint": "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical"}
    return {"parts": [
        {"ref": "U1", "value": "LM358", "symbol": "Amplifier_Operational:LM358",
         "footprint": "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm"},
        {"ref": "J1", "value": "IN", **strip}, {"ref": "J2", "value": "OUT", **strip},
        {"ref": "C1", "value": "100nF", "symbol": "Device:C", "footprint": C0402}],
        "nets": [{"name": "+5V", "nodes": [["U1", "8"], ["C1", "1"]]},
                 {"name": "GND", "nodes": [["U1", "4"], ["C1", "2"]]},
                 *({"name": f"IN{g}", "nodes": list(n[:2])} for g, n in enumerate(nodes, 1)),
                 *({"name": f"OUT{g}", "nodes": list(n[2:])} for g, n in enumerate(nodes, 1))]}


@pytest.mark.parametrize("gates", [1, 2])
def test_a_package_is_drawn_by_rule_however_many_gates_are_in_use(tmp_path, gates):
    """One gate and its supply pins are one body; two gates and the supply unit are three."""
    r = _build(_op_amps(gates), tmp_path)
    assert r["sheet_layout"]["drawn_by"] == "rule", r["sheet_layout"]
    assert r["placed_refs"] == ["C1", "J1", "J2", "U1"]
    assert r["netlist_partition"]["ok"]
    assert r["schematic_erc"]["errors"] == 0


# --- what ships ---------------------------------------------------------------


def test_the_sheet_is_drawn_by_rule_and_says_so(switch):
    r, out = switch
    block = r["sheet_layout"]
    assert (block["asked"], block["drawn_by"], r["engine"]) == ("auto", "rule", "rule")
    assert block["reason"]
    assert r["ok"] is True
    assert r["schematic_erc"]["checked"]
    assert r["schematic_erc"]["errors"] == 0
    assert set(extract_part_positions(out / "p.kicad_sch")) == {p["ref"] for p in
                                                                _switch()["parts"]}


def test_names_agree_with_the_board_without_a_global_label(switch):
    r, out = switch
    partition = r["netlist_partition"]
    assert partition["checked"]
    assert partition["names_checked"]
    assert (partition["ok"], partition["merged"], partition["split"], partition["renamed"]) == (
        True, [], [], [])
    assert "global_label" not in _sheet(out)                                         # O12
    report = out.parent / "parity.json"
    subprocess.run([str(KiCadCli().binary), "pcb", "drc", "--schematic-parity", "--format", "json",
                    "-o", str(report), str(out / "p.kicad_pcb")], check=False, capture_output=True)
    assert json.loads(report.read_text())["schematic_parity"] == []


def test_a_reader_with_the_spec_finds_the_renamed_nets_on_the_board(switch, tmp_path):
    """``DRAIN`` is drawn as wire alone, so the board calls it by KiCad's name. The graders look
    a net up by its spec name, also on a routed copy and without the build result."""
    from silkrein.layout.authoring.pcb.board_net_names import followed_names
    r, out = switch
    want = {f["spec_net"]: f["board_net"] for f in r["netlist_partition"]["auto_names_followed"]}
    assert want["DRAIN"].startswith("Net-(")
    assert followed_names(_switch(), out / "p.kicad_pcb") == want
    copy_of = out / "p.routed.kicad_pcb"
    copy_of.write_bytes((out / "p.kicad_pcb").read_bytes())
    assert followed_names(_switch(), copy_of) == want
    copy_of.unlink()
    alone = tmp_path / "p.kicad_pcb"                       # without the record: not guessed
    alone.write_bytes((out / "p.kicad_pcb").read_bytes())
    assert "DRAIN" not in followed_names(_switch(), alone)


def test_a_scan_that_cannot_read_the_rule_sheet_has_not_passed_it(tmp_path, monkeypatch):
    def blind(out, _strict):
        UnreadSheets("lethal_net_merge").note(out / "p.kicad_sch", "it broke off")
        return {"total": 0, "items": []}

    monkeypatch.setattr(rule_sheet_stage, "_scan_net_merge", blind)
    block = _build(_divider(), tmp_path)["sheet_layout"]
    assert block["drawn_by"] == "search"
    assert "the lethal_net_merge scan could not read the sheet: it broke off" in block["reason"]


def test_a_wrong_symbol_is_told_once_with_the_right_one(switch):
    from silkrein.authoring.authoring.spec_check import check_spec
    r, _out = switch
    right = "Transistor_FET:2N7002"
    assert [(s["ref"], s["old"], s["new"], s["how"]) for s in r["sheet_layout"]["substitutions"]
            ] == [("Q1", "Connector_Generic:Conn_01x03", right, "stock")]
    told = [f for f in r["spec_check"]["findings"] if f["rule"] == "parts.chip_as_connector"]
    assert len(told) == 1
    assert right in told[0]["message"]
    assert len([w for w in r["warnings"] if right in w]) == 1
    checked = [f for f in check_spec(_switch())["findings"] if right in f["message"]]
    assert [f["rule"] for f in checked] == ["parts.chip_as_connector"]


def test_a_length_class_is_flagged_and_declared(tmp_path):
    """ERC asks the project for the class a flag names, in the check before shipping too."""
    spec = _divider()
    spec["nets"][2]["length_class"] = "matched"
    r = _build(spec, tmp_path)
    assert r["sheet_layout"]["drawn_by"] == "rule", r["sheet_layout"]
    assert _sheet(tmp_path).count("(netclass_flag") == 1
    assert "undefined_netclass" not in r["schematic_erc"]["by_type"]


def _symbol(text: str, ref: str) -> str:
    """The instance block of one part."""
    blocks = text.split("\n\t(symbol")[1:]
    return next(b for b in blocks if f'"Reference" "{ref}"' in b)


def test_the_sheet_carries_what_a_searched_one_does(switch):
    r, out = switch
    text = _sheet(out)
    q1 = _symbol(text, "Q1")
    assert f'"Footprint" "{SOT23}"' in q1
    assert "2N7002-7-F" in q1
    assert "(dnp yes)" in _symbol(text, "Rpd")
    assert "(dnp no)" in _symbol(text, "Rg")
    assert '"Purpose" "Holds the gate down in reset."' in _symbol(text, "Rpd")
    assert '(title "Low side switch")' in text
    assert '(rev "B")' in text
    assert "power:PWR_FLAG" in text
    assert "power:GND" in text
    assert r["captions"]["applied"]
    assert r["captions"]["overlaps_after"] == 0
    root = json.loads((out / "p.kicad_pro").read_text())["sheets"][0][0]
    assert f'(uuid "{root}")' in text
    assert f'(path "/{root}"' in q1


def test_the_board_is_the_same_whoever_drew_the_sheet(switch, tmp_path):
    _r, out = switch
    _build(_switch(), tmp_path, sheet_layout="search")

    def shape(folder):
        """The board without identifiers, and with every net under its spec name."""
        text = re.sub(r'\((uuid|path|tstamp) "[^"]*"\)', "", (folder / "p.kicad_pcb").read_text())
        text = re.sub(r'\(property "(Sheetname|Sheetfile|Datasheet|Description)" .*?\n\t\t\)', "",
                      text, flags=re.DOTALL)
        names = dict(re.findall(r'\(net (\d+) "([^"]*)"\)', text))
        for number in names:
            text = re.sub(rf'\(net {number} "[^"]*"\)', f"(net {number})", text)
        return re.sub(r'\((pintype|pinfunction) "[^"]*"\)', "", text)

    assert shape(out) == shape(tmp_path)


def test_a_device_transistor_gets_the_pin_numbers_of_its_package(tmp_path):
    spec = _switch()
    spec["parts"][1].update(symbol="Device:Q_NMOS", value="NMOS")
    names = {"1": "G", "2": "S", "3": "D"}
    for net in spec["nets"]:
        net["nodes"] = [[r, names[p] if r == "Q1" else p] for r, p in net["nodes"]]
    r = _build(spec, tmp_path)
    assert r["sheet_layout"]["drawn_by"] == "rule", r["sheet_layout"]
    assert r["netlist_partition"]["ok"] is True
    assert r["package_pin_numbers"]
    pins = set(re.findall(r'\(pin "([^"]*)"', _symbol(_sheet(tmp_path), "Q1")))
    assert pins == {"1", "2", "3"}


# --- rebuilding ---------------------------------------------------------------


def _move(sch: Path, ref: str, dx: float, dy: float) -> tuple[float, float]:
    """Move one symbol as a hand in the editor does: its own line, no wire."""
    text, ((x, y), _rot) = sch.read_text(), extract_part_positions(sch)[ref]
    start = text.index("(at ", text.rindex("(lib_id", 0, text.index(f'"Reference" "{ref}"')))
    end = text.index(")", start)
    to = round(x + dx, 4), round(y + dy, 4)
    turn = text[start:end].split()[3]
    sch.write_text(f"{text[:start]}(at {to[0]:g} {to[1]:g} {turn}{text[end:]}")
    return to


def test_a_part_moved_by_hand_stays_on_a_rule_drawn_sheet(tmp_path):
    _build(_switch(), tmp_path)
    sch = tmp_path / "p.kicad_sch"
    assert lock_path_for(sch).is_file()
    to = _move(sch, "C1", 7.62, 5.08)
    before = extract_part_positions(sch)
    r = _build(_switch(), tmp_path)
    block = r["sheet_layout"]
    assert (block["drawn_by"], block["hand_placed"]) == ("rule", ["C1"]), block
    assert extract_part_positions(sch) == before
    assert before["C1"][0] == to
    assert r["netlist_partition"]["ok"]
    assert r["schematic_erc"]["errors"] == 0
    again = sch.read_bytes()
    spec = _switch()
    spec["parts"][4]["value"] = "470"                     # a later change keeps the move too
    r = _build(spec, tmp_path)
    assert extract_part_positions(sch)["C1"][0] == to
    assert sch.read_bytes() != again
    r = _build(_switch(), tmp_path, preserve_edits=False)  # and only this lets it go
    assert "hand_placed" not in r["sheet_layout"]
    assert extract_part_positions(sch)["C1"][0] != to


def test_a_gate_moved_by_hand_stays_and_the_others_with_it(tmp_path):
    """The gates of a package share a reference; the lock knows each by its unit."""
    _build(_op_amps(2), tmp_path)
    sch = tmp_path / "p.kicad_sch"
    was, text = extract_unit_poses(sch), sch.read_text()
    (x, y), _rot, _mirror = was["U1#u2"]
    pose = next(m for m in re.finditer(r"\(at (\S+) (\S+) ", text)
                if (float(m[1]), float(m[2])) == (x, y))
    sch.write_text(text.replace(pose[0], f"(at {pose[1]} {round(y + 25.4, 4)} ", 1))
    moved = extract_unit_poses(sch)
    assert {k for k in was if was[k] != moved[k]} == {"U1#u2"}
    r = _build(_op_amps(2), tmp_path)
    block = r["sheet_layout"]
    assert (block["drawn_by"], block["hand_placed"]) == ("rule", ["U1#u2"]), block
    assert extract_unit_poses(sch) == moved
    assert r["netlist_partition"]["ok"]
    grown = _op_amps(2)                      # another circuit: the sheet is laid out again
    grown["parts"].append({**grown["parts"][-1], "ref": "C2"})
    for net, pad in (("+5V", "1"), ("GND", "2")):
        next(n for n in grown["nets"] if n["name"] == net)["nodes"].append(["C2", pad])
    r = _build(grown, tmp_path)
    assert (r["sheet_layout"]["drawn_by"], r["sheet_layout"]["hand_placed"]) == (
        "rule", ["U1#u2"]), r["sheet_layout"]
    now = extract_unit_poses(sch)
    assert now["U1#u2"] == moved["U1#u2"]
    assert sum(now[k] == moved[k] for k in moved) > 1                # and others where they were


def test_what_is_drawn_by_hand_on_a_rule_drawn_sheet_is_named_when_it_goes(tmp_path):
    """Wires and labels are redrawn, as on any sheet, and the result says so (#494)."""
    assert _build(_divider(), tmp_path)["sheet_layout"]["drawn_by"] == "rule"
    sch = tmp_path / "p.kicad_sch"
    wire = ('\t(wire (pts (xy 25.4 25.4) (xy 38.1 25.4))'
            ' (uuid "0f0e0d0c-0b0a-4908-8706-050403020100"))\n')
    head, tail = sch.read_text().rsplit(")", 1)
    sch.write_text(head + wire + ")" + tail)
    r = _build(_divider(), tmp_path)
    assert r["sheet_layout"]["drawn_by"] == "rule"
    assert [(d["sheet"], d["wires"], d["restored"]) for d in r["drawn_edits"]["dropped"]] == [
        ("p.kicad_sch", 1, 0)]
    assert "25.4 25.4" not in sch.read_text()


def test_a_move_on_a_searched_sheet_keeps_that_engine(searched, tmp_path):
    _r, out = searched
    for f in out.iterdir():
        (tmp_path / f.name).write_bytes(f.read_bytes())
    r = _build(_divider(), tmp_path)
    assert r["sheet_layout"]["drawn_by"] == "search"
    assert "drawn by the search engine" in r["sheet_layout"]["reason"]
    assert _sheet(tmp_path) == _sheet(out)


def test_a_wire_under_a_moved_part_goes_round_it():
    """The part goes on free paper, onto the supply rail and onto the gate wire."""
    from silkrein.schematic.authoring.rule_layout import draw, metrics
    from silkrein.schematic.authoring.rule_layout.connectivity import netcheck
    d = draw(_switch()).drawing
    where = d.parts["C1"]
    for dx, dy in ((-5.08, 5.08), (7.62, -3.81), (7.62, 16.51)):
        x, y = where.at_mm
        h = held.hold(d, {"C1": ((x + dx, y + dy), where.rotation_deg, where.mirror)})
        assert netcheck(h) == set()
        found = metrics(h)
        assert [k for k in ("body_overlap", "wire_through_body", "wire_on_foreign_pin",
                            "glyph_on_body") if found.get(k)] == []
    assert d.parts["C1"] == where                                      # a copy was changed


def test_an_unchanged_spec_keeps_the_sheet(switch):
    r, out = switch
    before = (out / "p.kicad_sch").read_bytes()
    again = _build(_switch(), out)
    assert again["schematic_reuse"]["how"] == "kept"
    assert (out / "p.kicad_sch").read_bytes() == before
    assert again["sheet_layout"] == r["sheet_layout"]
    assert again["netlist_partition"]["ok"]


def test_the_choice_is_part_of_the_reuse_key(searched, tmp_path):
    """A sheet recorded under one choice is not handed out under the other."""
    _build(_divider(), tmp_path)
    r = _build(_divider(), tmp_path, sheet_layout="search")
    assert r["sheet_layout"]["drawn_by"] == "search"
    assert r["schematic_reuse"]["how"] != "kept"
    assert r["engine"] == "sch_gd"


# --- what is left out ---------------------------------------------------------


def _raises(*_a, **_k):
    msg = "seeded"
    raise RuntimeError(msg)


_draw_sheet = rule_bridge.draw_sheet


def _with_fault(*a, **k):
    got = _draw_sheet(*a, **k)
    return dataclasses.replace(got, report=dataclasses.replace(
        got.report, faults={"wire_through_body": 1}))


def _missing_a_must(*a, **k):
    got = _draw_sheet(*a, **k)
    rules = tuple(dataclasses.replace(r, met=False, findings=("seeded",)) if r.id == "O12" else r
                  for r in got.report.rules)
    return dataclasses.replace(got, report=dataclasses.replace(got.report, rules=rules))


def test_a_failed_caption_pass_ships_the_sheet_and_is_tried_again(tmp_path, monkeypatch):
    from silkrein.schematic.authoring.sch import caption_place
    with monkeypatch.context() as m:
        m.setattr(caption_place, "retext", _raises)
        r = _build(_divider(), tmp_path)
    assert r["sheet_layout"]["drawn_by"] == "rule"
    assert r["captions"]["applied"] is False
    r = _build(_divider(), tmp_path)
    assert r["captions"]["applied"] is True
    assert _build(_divider(), tmp_path)["schematic_reuse"]["how"] == "kept"


@pytest.mark.parametrize(("where", "name", "seeded", "reason"), [
    (rule_bridge, "draw_sheet", _raises, "RuntimeError: seeded"),
    (rule_bridge, "draw_sheet", _with_fault, "wire_through_body x1"),
    (rule_bridge, "draw_sheet", _missing_a_must, "rule O12 (seeded)"),
    (rule_sheet_stage, "check_netlist_partition",
     lambda *_a, **_k: {"checked": True, "ok": False}, "netlist"),
    (rule_sheet_stage, "check_netlist_partition",
     lambda *_a, **_k: {"checked": False, "reason": "seeded"}, "not checked: seeded"),
    (rule_sheet_stage, "schematic_erc",
     lambda _p: {"checked": True, "errors": 1, "errors_by_type": {"seeded": 1}}, "seeded"),
    (rule_sheet_stage, "schematic_erc", lambda _p: {"checked": False, "reason": "seeded"},
     "seeded"),
    (rule_sheet_stage, "text_overlaps", lambda _p: [("a", "b")] * 3, "text over text x3"),
    (rule_sheet_stage, "_seconds", lambda _s: 0.0, "no time left"),
    (rule_bridge, "write_lock", _raises, "RuntimeError: seeded"),
])
def test_a_sheet_that_fails_a_check_is_the_search_engines(
        searched, tmp_path, monkeypatch, where, name, seeded, reason):
    monkeypatch.setattr(where, name, seeded)
    r = _build(_divider(), tmp_path)
    block = r["sheet_layout"]
    assert (block["drawn_by"], r["engine"], r["ok"]) == ("search", "sch_gd", True)
    assert reason in block["reason"]
    assert _sheet(tmp_path) == _sheet(searched[1])


def test_one_touching_text_is_a_warning_and_no_reason_to_change_the_engine(
        tmp_path, monkeypatch):
    monkeypatch.setattr(rule_sheet_stage, "text_overlaps", lambda _p: [("a", "b")])
    r = _build(_divider(), tmp_path)
    assert r["sheet_layout"]["drawn_by"] == "rule"
    assert "the sheet has text over text x1" in r["warnings"]


@pytest.mark.parametrize("name", ["qspi_flash", "audio_max98357", "lowside_relay"])
def test_what_a_symbol_does_to_itself_is_no_fault_of_the_sheet(tmp_path, name):
    """Two pin texts that touch inside KiCad's symbol, and a contact that is part of its pin."""
    from tests._circuits_366 import circuit
    got = _build(circuit(name), tmp_path / "o")["sheet_layout"]
    assert got["drawn_by"] == "rule", got["reason"]


def test_no_time_for_it_never_stops_the_build(searched, tmp_path, monkeypatch):
    monkeypatch.setattr(rule_sheet_stage, "MAX_SECONDS", 0.0)
    r = _build(_divider(), tmp_path)
    assert r["sheet_layout"]["drawn_by"] == "search"
    assert "no time left" in r["sheet_layout"]["reason"]
    assert _sheet(tmp_path) == _sheet(searched[1])


def test_the_text_check_reads_kicads_plot(switch, tmp_path):
    """Two values put on one another are found; the sheet as it shipped has none."""
    from silkrein.schematic.authoring.sch.caption_ink import text_overlaps
    _r, out = switch
    assert text_overlaps(out / "p.kicad_sch") == []
    text = _sheet(out)
    at = re.search(r'\(property "Value" "100k"\s*(\(at [^)]*\))', text)[1]
    crowded = re.sub(r'(\(property "Value" "100"\s*)\(at [^)]*\)', rf"\g<1>{at}", text)
    assert crowded != text
    (tmp_path / "p.kicad_sch").write_text(crowded)
    assert text_overlaps(tmp_path / "p.kicad_sch")


# --- the build around it ------------------------------------------------------


def test_the_board_comes_first_and_the_status_names_the_work(tmp_path, monkeypatch):
    said, seen = [], []
    monkeypatch.setattr(build_status, "doing", lambda what, *a, **k: said.append(what))

    def looking(*a, **k):
        seen.extend(p.name for p in tmp_path.iterdir())
        return _draw_sheet(*a, **k)

    monkeypatch.setattr(rule_bridge, "draw_sheet", looking)
    r = _build(_divider(), tmp_path, board_first=True, build_budget_seconds=120)
    assert r["sheet_layout"]["drawn_by"] == "rule"
    assert {"p.kicad_pcb", "p.kicad_pro"} <= set(seen)
    assert "p.kicad_sch" not in seen
    assert any("drafting rules" in s for s in said)
    assert schematic_erc(r["files"]["sch"])["errors"] == 0


def test_the_mcp_tool_passes_the_choice_on(tmp_path):
    """The block is in the full result and in the summary."""
    from silkrein.server.tools import authoring
    tool = getattr(authoring.build_project, "fn", authoring.build_project)
    for choice, engine, rows in (("auto", "rule", 20), ("search", "search", 0)):
        r = tool(_divider(), str(tmp_path / choice), project_name="p", sheet_layout=choice,
                 max_rows=rows)
        assert r["ok"], r
        assert r["sheet_layout"]["drawn_by"] == engine
