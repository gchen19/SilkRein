"""#719: ``check_sheets`` and ``compose_sheets``: a circuit divided into titled blocks on sheets."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from silkrein.authoring.sheets import check_sheets, compose, compose_sheets
from silkrein.authoring.sheets.division import repaired_division
from silkrein.core import sexpr
from silkrein.core.authoring.netlist_partition import _export_netlist
from silkrein.core.cli import KiCadCli
from silkrein.parts.authoring.pcb.spec_parse import parse_spec
from silkrein.parts.authoring.stock_symbols import stock_index
from silkrein.schematic.authoring.block_sheets import (
    Circuit,
    between,
    block,
    capacitors,
    further,
    project,
)
from silkrein.schematic.authoring.block_sheets.circuit import without_paths
from silkrein.schematic.authoring.block_sheets.page import pack
from silkrein.schematic.authoring.block_sheets.same_circuit import reworded, signature
from silkrein.schematic.authoring.block_sheets.sections import PAPERS
from silkrein.schematic.authoring.block_sheets.supply_notes import power_map
from silkrein.schematic.authoring.rule_layout import bodies
from silkrein.schematic.authoring.rule_layout.outside import KEY

from tests._circuits_366 import written
from tests._two_sheets_719 import BLOCKS, saved, two_sheets


@pytest.fixture(scope="module", autouse=True)
def _needs_kicad():
    try:
        KiCadCli()
    except FileNotFoundError:
        pytest.skip("kicad-cli is not installed")
    if "MCU_Microchip_ATtiny:ATtiny1616-S" not in stock_index():
        pytest.skip("KiCad's symbol libraries are not installed")


def _part(spec, ref):
    return next(p for p in spec["parts"] if p["ref"] == ref)


def _codes(entries):
    return {e["code"] for e in entries}


# --- the check
def test_a_good_division_is_clean_and_says_what_it_moves(tmp_path):
    got = check_sheets(saved(tmp_path, two_sheets()))
    assert got["ok"] and got["errors"] == [] and got["warnings"] == []
    assert [s["name"] for s in got["sheets"]] == ["power", "control"]
    # the pull-ups of the bus go from the display connector to the controller, with the reason
    assert got["moves_count"] == 2
    assert all("pull-up" in m for m in got["moves"])
    assert list(tmp_path.iterdir()) == [tmp_path / "spec.json"]


def _no_sheet(spec):
    del _part(spec, "D2")["sheet"]
    spec["clusters"][-1]["parts"].remove("D2")
    del spec["sheets"]


def _no_block(spec):
    spec["clusters"][-1]["parts"].remove("D2")


def _same_title(spec):
    spec["clusters"][-1]["title"] = "Lamp 1"


def _two_blocks(spec):
    spec["clusters"][-1]["parts"].append("Q1")


@pytest.mark.parametrize(("spoil", "code", "named"), [
    (_no_sheet, "part_without_a_sheet", "D2"),
    (_no_block, "part_in_no_block", "D2"),
    (_same_title, "title_used_twice", "Lamp 1"),
    (_two_blocks, "spec", "Q1"),
])
def test_an_error_names_what_is_wrong_and_nothing_is_drawn(tmp_path, spoil, code, named):
    spec = two_sheets()
    spoil(spec)
    path = saved(tmp_path, spec)
    got = check_sheets(path)
    assert not got["ok"] and _codes(got["errors"]) == {code}
    assert named in got["errors"][0]["message"]
    refused = compose_sheets(path, tmp_path / "out", "lamp")
    assert refused["errors"] == got["errors"] and not (tmp_path / "out").exists()


def test_a_spec_that_cannot_be_read_is_an_error_and_not_a_crash(tmp_path):
    assert _codes(check_sheets(tmp_path / "none.json")["errors"]) == {"spec_file"}
    (tmp_path / "bad.json").write_text("{")
    assert _codes(check_sheets(tmp_path / "bad.json")["errors"]) == {"spec_file"}


def test_a_signal_that_ends_at_one_pin_is_reported(tmp_path):
    """A test copy that had lost a pin was once judged by the owner as another circuit."""
    spec = two_sheets()
    lamp = next(n for n in spec["nets"] if n["name"] == "LAMP2")
    lamp["nodes"] = [x for x in lamp["nodes"] if x[0] == "U2"]
    got = check_sheets(saved(tmp_path, spec))
    told = next(w for w in got["warnings"] if w["code"] == "open_net")
    assert "LAMP2" in told["about"]


def test_notes_that_are_not_drawn_are_named(tmp_path):
    spec = two_sheets() | {"annotations": [{"text": "Two lamps.\nOne at a time."}]}
    got = check_sheets(saved(tmp_path, spec))
    told = next(w for w in got["warnings"] if w["code"] == "notes_not_drawn")
    assert got["ok"] and told["about"] == ["Two lamps."]


def test_sheets_without_blocks_are_divided_by_the_rule_and_it_says_so(tmp_path):
    got = check_sheets(saved(tmp_path, two_sheets(clusters=False)))
    assert got["ok"] and _codes(got["warnings"]) == {"no_title"}
    assert sum(b["parts"] for s in got["sheets"] for b in s["blocks"]) == 20


def test_sections_name_units_of_the_parts_of_their_cluster():
    spec = two_sheets()
    spec["clusters"][2]["sections"] = {"U2B": "Display port"}
    cluster = parse_spec(spec, strict=False).clusters[2]
    assert cluster.sections == {"U2B": "Display port"}
    spec["clusters"][2]["sections"] = {"U1B": "Not in this block"}
    with pytest.raises(ValueError, match="U1B"):
        parse_spec(spec, strict=False)


# --- the drawing
@pytest.fixture(scope="module")
def drawn(tmp_path_factory):
    folder = tmp_path_factory.mktemp("lamp")
    path = saved(folder, two_sheets())
    return path, folder / "out", compose_sheets(path, folder / "out", "lamp", effort="preview")


def _drawings(out: Path) -> dict:
    return {p.name: p.read_bytes() for p in out.iterdir()
            if p.suffix in (".kicad_sch", ".kicad_pro")}


def test_kicad_reads_the_circuit_of_the_spec(drawn):
    _path, out, got = drawn
    assert got["ok"], got
    assert got["netlist"]["ok"] and got["erc"] == {
        "checked": True, "errors": 0, "error_list": [], "warnings": {},
        "warning_list": []}
    pins = {pin for nodes in _export_netlist(out / "lamp.kicad_sch").values() for pin in nodes}
    assert {(r, str(p)) for n in two_sheets()["nets"] for r, p in n["nodes"]} <= pins


def test_every_page_has_a_picture_and_its_titles(drawn):
    _path, out, got = drawn
    assert [s["name"] for s in got["sheets"]] == ["(top page)", "power", "control"]
    assert all(Path(s["png"]).is_file() for s in got["sheets"])
    text = (out / "control.kicad_sch").read_text() + (out / "power.kicad_sch").read_text()
    assert all(f'"{title}"' in text for title, _refs in BLOCKS.values())
    assert "Power map" in (out / "lamp.kicad_sch").read_text()


def test_an_equal_block_is_drawn_once(drawn):
    blocks = {b["title"]: b for s in drawn[2]["sheets"] for b in s.get("blocks", ())}
    assert blocks["Lamp 2"].get("reused") and not blocks["Lamp 1"].get("reused")


def test_a_second_call_keeps_every_block_and_every_file(drawn):
    path, out, _got = drawn
    before = _drawings(out)
    again = compose_sheets(path, out, "lamp", effort="preview", render=False)
    assert all(b["reused"] for s in again["sheets"] for b in s.get("blocks", ()))
    assert _drawings(out) == before and again["warnings"] == []


def test_the_spec_as_drawn_gives_the_same_sheets_and_moves_nothing(drawn, tmp_path):
    _path, out, got = drawn
    assert check_sheets(got["spec_as_drawn"])["moves"] == []
    again = compose_sheets(got["spec_as_drawn"], tmp_path, "lamp", effort="preview", render=False)
    assert again["ok"]
    assert _drawings(tmp_path) == _drawings(out)


def test_a_file_changed_by_hand_is_copied_before_it_is_replaced(drawn, tmp_path):
    path, out, _got = drawn
    for name, data in _drawings(out).items():
        (tmp_path / name).write_bytes(data)
    mine = tmp_path / "power.kicad_sch"
    mine.write_text(mine.read_text() + "\n")
    rules = json.loads((tmp_path / "lamp.kicad_pro").read_text())
    rules["net_settings"] = {"classes": [{"name": "Default", "clearance": 0.33}]}
    (tmp_path / "lamp.kicad_pro").write_text(json.dumps(rules))
    got = compose_sheets(path, tmp_path, "lamp", effort="preview", render=False)
    kept = next(w["about"] for w in got["warnings"] if w["code"] == "backed_up")
    assert [k.split(".")[0] for k in kept] == ["power"]
    assert (tmp_path / kept[0]).read_text().endswith("\n\n")
    # the rules and net classes in the project file are not this tool's
    now = json.loads((tmp_path / "lamp.kicad_pro").read_text())
    assert now["net_settings"] == rules["net_settings"] and len(now["sheets"]) == 3


def test_a_block_that_is_not_drawn_is_named_and_leaves_a_frame(monkeypatch, tmp_path):
    real = project.draw_all

    def one_declined(blocks, jobs):
        return [{**r, "result": "declined", "why": "too hard", "text": ""}
                if r["block"] == "Controller" else r for r in real(blocks, jobs)]

    monkeypatch.setattr(project, "draw_all", one_declined)
    got = compose_sheets(saved(tmp_path, two_sheets()), tmp_path / "out", "lamp",
                         effort="preview", render=False)
    assert not got["ok"] and got["parts_not_drawn"] == ["C3", "J2", "R3", "R4", "U2"]
    assert got["netlist"]["ok"], "the parts that are drawn are wired as in the spec"
    assert "NOT DRAWN: Controller" in (tmp_path / "out" / "control.kicad_sch").read_text()
    assert "divide" in got["next"]


def test_one_sheet_can_be_drawn_alone(tmp_path):
    path = saved(tmp_path, two_sheets())
    got = compose_sheets(path, tmp_path / "out", "lamp", sheets=["power"], effort="preview",
                         render=False)
    assert [s["name"] for s in got["sheets"]] == ["(top page)", "power"] and not got["ok"]
    wrong = compose_sheets(path, tmp_path / "out", "lamp", sheets=["radio"])
    assert "radio" in wrong["errors"][0]["message"]


def test_the_other_sheets_stay_when_one_is_drawn_again(drawn, tmp_path):
    """They were drawn as a preview, and a block of one of them has changed since."""
    _path, out, _got = drawn
    copy = tmp_path / "out"
    shutil.copytree(out, copy)
    spec = two_sheets()
    _part(spec, "R5")["value"] = "4.7k"
    got = compose_sheets(saved(tmp_path, spec), copy, "lamp", sheets=["power"], render=False)
    assert got["ok"] and [s["name"] for s in got["sheets"]] == ["(top page)", "power", "control"]
    blocks = {b["title"]: b for b in got["sheets"][2]["blocks"]}
    assert not blocks["Lamp 1"].get("reused") and blocks["Controller"]["reused"]
    listed = {name for _uuid, name in json.loads((copy / "lamp.kicad_pro").read_text())["sheets"]}
    assert {"power", "control"} <= listed


def test_a_drawing_with_wrong_nets_leaves_copies_of_the_good_one(drawn, monkeypatch, tmp_path):
    _path, out, _got = drawn
    copy = tmp_path / "out"
    shutil.copytree(out, copy)
    before = (copy / "power.kicad_sch").read_bytes()
    monkeypatch.setattr(compose, "_netlist", lambda *_a: {"checked": True, "ok": False})
    monkeypatch.setattr(compose, "_erc", lambda *_a: {"checked": False, "reason": "no"})
    spec = two_sheets()
    _part(spec, "C1")["value"] = "47uF"
    got = compose_sheets(saved(tmp_path, spec), copy, "lamp", effort="preview", render=False)
    names = next(w for w in got["warnings"] if w["code"] == "backed_up")["about"]
    assert not got["ok"] and "do not use" in got["next"]
    assert [(copy / n).read_bytes() for n in names if n.startswith("power")] == [before]


def test_erc_that_did_not_run_and_pins_kicad_does_not_know_are_said(monkeypatch, tmp_path):
    monkeypatch.setattr(compose, "_netlist",
                        lambda *_a: {"checked": True, "ok": True, "unverified_pins": 2})
    monkeypatch.setattr(compose, "_erc", lambda *_a: {"checked": False, "reason": "no"})
    got = compose_sheets(saved(tmp_path, two_sheets()), tmp_path / "out", "lamp",
                         effort="preview", render=False)
    assert "ERC did not run" in got["next"] and "unverified_pins" in _codes(got["warnings"])


def _signs(spec) -> dict:
    divided = repaired_division(spec, parse_spec(spec, strict=False))[0]
    bare = {k: v for k, v in spec.items() if k not in ("clusters", "sheets")}
    work = project._Work(project._divided(bare, divided), divided, project.Options())
    return {j.title: j.sign for j in work.jobs}


def test_equal_blocks_with_grounds_of_their_own_keep_them_apart(tmp_path):
    """Two isolated channels whose far supply and ground have no name: one drawing for both gave
    both the same ground symbol, and that is a short."""
    parts, clusters = ["J9 | supply | x2"], [{"name": "in", "title": "Supply", "parts": ["J9"]}]
    nets = ["+3V3: J9.1 U1.1 C11.1 U2.1 C21.1", "GND: J9.2 U1.4 C11.2 U2.4 C21.2"]
    for i in "12":
        parts += [f"U{i} | ISO7721 | Isolator:ISO7721D | Package_SO:SOIC-8_3.9x4.9mm_P1.27mm",
                  f"C{i}1 | 100nF", f"C{i}2 | 100nF", f"J{i} | far side | x4"]
        nets += [f"Net-(U{i}-VCC2): U{i}.8 C{i}2.1 J{i}.1",
                 f"Net-(U{i}-GND2): U{i}.5 C{i}2.2 J{i}.2",
                 f"OUT{i}: U{i}.7 J{i}.3", f"IN{i}: U{i}.6 J{i}.4"]
        clusters.append({"name": f"ch{i}", "title": f"Channel {i}",
                         "parts": [f"U{i}", f"C{i}1", f"C{i}2", f"J{i}"]})
    spec = written("\n".join(parts), "\n".join(nets)) | {"clusters": clusters}
    got = compose_sheets(saved(tmp_path, spec), tmp_path / "out", "iso", effort="preview",
                         render=False)
    assert got["netlist"]["merged"] == [] and got["ok"], got["netlist"]


@pytest.mark.parametrize(("key", "value"), [
    ("pwr_flag", True), ("length_class", "short"), ("purpose", "programming")])
def test_a_correction_of_a_net_inside_one_block_gives_a_new_drawing(key, value):
    """Its other blocks are kept. The key once held names and pins only (review of #1058)."""
    spec, before = two_sheets(), _signs(two_sheets())
    next(n for n in spec["nets"] if n["name"] == "UPDI")[key] = value
    after = _signs(spec)
    assert {t for t in before if before[t] != after[t]} == {"Controller"}
    assert before["Lamp 1"] == before["Lamp 2"], "equal blocks still share one drawing"


@pytest.mark.parametrize("leaving", [0, 8])
def test_names_made_up_in_a_tangled_block_join_and_part_no_nets(tmp_path, leaving):
    """Two pairs of controllers, 16 crossed signals nobody named in each. In the copy the names were
    those of the other pair, a short, and a net that left its block was open (review of #1123)."""
    chip = ("ATtiny2313A-S | MCU_Microchip_ATtiny:ATtiny2313A-S"
            " | Package_SO:SOIC-20W_7.5x12.8mm_P1.27mm")
    pads = [*range(1, 10), *range(11, 18)]
    crossed = [pads[7 * i % 16] for i in range(16)]
    parts = "\n".join([*(f"U{i} | {chip}" for i in range(1, 5)), "J1 | A | x10", "J2 | B | x10"])
    nets = ["+5V: J1.1 J2.1 U1.20 U2.20 U3.20 U4.20", "GND: J1.2 J2.2 U1.10 U2.10 U3.10 U4.10"]
    for plug, a, b in (("J1", "U1", "U2"), ("J2", "U3", "U4")):
        nets += [f"Net-({a}-Pad{p}): {a}.{p} {b}.{q}" + f" {plug}.{i + 3}" * (i < leaving)
                 for i, (p, q) in enumerate(zip(pads, crossed, strict=True))]
    spec = written(parts, "\n".join(nets)) | {"clusters": [
        {"name": "a", "title": "First", "parts": ["U1", "U2"]},
        {"name": "b", "title": "Second", "parts": ["U3", "U4"]},
        {"name": "c", "title": "Plugs", "parts": ["J1", "J2"]}]}  # fmt: skip
    got = compose_sheets(saved(tmp_path, spec), tmp_path / "out", "two", effort="preview",
                         render=False)
    assert got["netlist"]["merged"] == got["netlist"]["split"] == [] and got["ok"]
    text = "".join(f.read_text() for f in (tmp_path / "out").glob("*.kicad_sch"))
    names = set(re.findall(r'label "(U\d)_', text))
    assert names & {"U1", "U2"} and names & {"U3", "U4"}, "both pairs go by name"


def test_a_name_made_up_for_a_net_is_reworded_with_its_part():
    text = '(label "U1_PA0") (label "U12B_OUT") (label "U1") (label "U9_X") (label "N1")'
    got = reworded(text, {"U1": "U3", "U12": "U4"}, {"N1": "N2"})
    assert got == '(label "U3_PA0") (label "U4B_OUT") (label "U1") (label "U9_X") (label "N2")'


def test_blocks_that_list_their_signals_by_name_share_no_drawing():
    """A copy of a block gets other labels, but its table "Signals" keeps the names."""
    spec = two_sheets()
    for net in spec["nets"]:
        if net["name"] in ("LAMP1", "LAMP2"):
            net |= {"purpose": "High lights the lamp.", "show_purpose": True}
    signs = _signs(spec)
    assert signs["Lamp 1"] != signs["Lamp 2"]


@pytest.mark.parametrize("wired", [99, -1])
def test_a_picture_belongs_to_its_sheet_and_the_sheets_keep_their_order(
        monkeypatch, tmp_path, wired):
    """The wires of the top page are shorter with the third sheet in the middle, and the first part
    of the spec is on the second sheet (review of #1058)."""
    nets = [f"X{i}: J1.{i} J3.{i}\nY{i}: J3.{i + 3} J2.{i}" for i in (1, 2, 3)]
    spec = written("J2 | b | x8\nJ1 | a | x8\nJ3 | c | x8",
                   "\n".join([*nets, "GND: J1.8 J2.8 J3.8"]))
    names = {"J1": "alpha", "J2": "beta", "J3": "gamma"}
    for p in spec["parts"]:
        p["sheet"] = names[p["ref"]]
    spec["sheets"] = [{"name": n, "title": n.title()} for n in names.values()]
    spec["clusters"] = [{"name": r, "title": f"Block {r}", "parts": [r]} for r in names]
    real = project.Options
    monkeypatch.setattr(compose, "Options", lambda **kw: real(**kw, wired=wired))
    got = compose_sheets(saved(tmp_path, spec), tmp_path / "out", "o", effort="preview")
    rows = {s["name"]: s for s in got["sheets"]}
    assert got["ok"] and list(rows) == ["(top page)", "alpha", "beta", "gamma"]
    assert rows["(top page)"]["joined_by"] == ("wires" if wired > 0 else "names")
    root = (tmp_path / "out" / "o.kicad_sch").read_text()
    drawn = re.findall(r'"Sheetname" "(\w+)".*?\(page "(\d+)"', root, re.DOTALL)
    assert len(drawn) == 3
    assert {n: f"o_p{page}.png" for n, page in drawn} == {
        n: Path(rows[n]["png"]).name for n in names.values()}
    if wired > 0:
        assert [n for n, _page in drawn] != list(names.values()), "or this shows nothing"


def test_two_names_that_differ_by_a_slash_stay_two():
    nets = [{"name": n, "nodes": []} for n in ("VPP/MCLR", "VPP_MCLR", "A/VPP/MCLR", "VPP_MCLR_2")]
    names = [n["name"] for n in without_paths({"parts": [], "nets": nets})["nets"]]
    assert len(set(names)) == 4 and names[1] == "VPP_MCLR" and names[3] == "VPP_MCLR_2"
    assert not any("/" in n for n in names)


def test_a_symbol_that_joins_two_nets_is_an_error_and_not_a_crash(tmp_path):
    spec = two_sheets()  # A4 and B9 of the USB socket stand on one point of its symbol
    nets = {n["name"]: n["nodes"] for n in spec["nets"]}
    nets["VBUS"].remove(["J1", "B9"])
    nets["GND"].append(["J1", "B9"])
    got = check_sheets(saved(tmp_path, spec))
    assert not got["ok"] and _codes(got["errors"]) == {"circuit"}
    assert "J1" in got["errors"][0]["message"]


def test_a_short_is_said_before_anything_else():
    got = {"blocks": [{"result": "declined"}, {"result": "not asked for"}]}
    short = {"checked": True, "ok": False, "merged": [{}], "split": []}
    assert "do not use" in compose._next(got, short, {"checked": True})
    # the port of a net may have been on the block that is missing
    apart = {"checked": True, "ok": False, "merged": [], "split": [{}]}
    assert "divide" in compose._next(got, apart, {"checked": True})
    assert "do not use" in compose._next({"blocks": [{"result": "drawn"}]}, apart, {})
    assert "divide" in compose._next(got, {"checked": True, "ok": True}, {"checked": True})


def test_replaced_symbols_and_missed_rules_are_said_of_a_copy_too():
    entry = {"row": {"text": '(property "Reference" "Q1"', "texts": [], "faults": {},
                     "result": "drawn", "symbols_replaced": ["Q1: A:B -> C:D (no pins)"],
                     "rules_missed": ["R7: Q1 beside R1"]},
             "refs": {"Q1": 0, "R1": 1}, "nets": {}}
    job = SimpleNamespace(sheet="s", title="t", refs={"Q2": 0, "R12": 1}, nets={})
    said = compose._block(project._copy_of(entry, job))
    assert said["symbols_replaced"] == ["Q2: A:B -> C:D (no pins)"]
    assert said["rules_missed"] == ["R7: Q2 beside R12"]


def test_a_section_title_that_is_not_drawn_is_named(tmp_path):
    """Two banks of the chip are wired and get their frames, the units C and D do not."""
    banks = {"A": "9 10 11 12 21 13 20 6 14 17 15 16", "B": "23 25 26 27 28 31 32 34 35 36 37 38"}
    nets = [f"{b}{i}: U1.{p} J{k}.{i}" for k, (b, pins) in enumerate(banks.items(), 1)
            for i, p in enumerate(pins.split(), 1)]
    spec = written("U1 | ICE40 | FPGA_Lattice:ICE40UP5K-SG48ITR | "
                   "Package_DFN_QFN:QFN-48-1EP_7x7mm_P0.5mm_EP5.6x5.6mm\n"
                   "J1 | left | x12\nJ2 | right | x12", "\n".join(nets))
    spec["clusters"] = [{"name": "f", "title": "Banks", "parts": ["U1", "J1", "J2"],
                         "sections": {f"U1{c}": f"Section {c}" for c in "ABCD"}}]
    got = compose_sheets(saved(tmp_path, spec), tmp_path / "out", "fpga", effort="preview",
                         render=False)
    said = [b["titles_not_drawn"] for s in got["sheets"] for b in s.get("blocks", ())
            if "titles_not_drawn" in b]
    assert said == [["U1C: Section C", "U1D: Section D"]]
    text = "".join(p.read_text() for p in (tmp_path / "out").glob("*.kicad_sch"))
    assert [c for c in "ABCD" if f'"Section {c}"' in text] == ["A", "B"]


def test_nothing_is_said_of_the_stand_ins_for_ports():
    rule = SimpleNamespace(id="O2", text="one rail", findings=("PORT900 pin 1 is low", "U1 is low"))
    only = SimpleNamespace(id="O3", text="flow", findings=("PORT901 is on the left",))
    assert block._missed(SimpleNamespace(missed=(rule, only))) == ["O2: U1 is low"]


def test_a_copy_renames_a_net_with_a_quote_in_its_name():
    text = f'(label {sexpr.quote(chr(34) + "A")} (at 0 0 0))'
    assert sexpr.loads(reworded(text, {}, {'"A': 'B"\\'}))[1] == 'B"\\'


def test_sheets_whose_names_give_one_file_name_get_two(tmp_path):
    spec = two_sheets()
    names = {"power": "Main I/O", "control": "main i.o"}
    for thing in (*spec["parts"], *spec["sheets"]):
        key = "sheet" if "sheet" in thing else "name"
        thing[key] = names[thing[key]]
    got = compose_sheets(saved(tmp_path, spec), tmp_path / "out", "lamp", effort="preview",
                         render=False)
    files = [s["file"] for s in got["sheets"]]
    assert got["ok"] and len({f.lower() for f in files}) == 3


# --- what one block has to know
def test_a_copy_with_another_footprint_is_another_circuit():
    spec = {"parts": [{"ref": "R1", "symbol": "Device:R", "value": "1k", "footprint": "A:B"}],
            "nets": [{"name": "X", "nodes": [["R1", "1"]]}]}
    other = json.loads(json.dumps(spec).replace("R1", "R2").replace('"X"', '"Y"'))
    assert signature(spec, {}, {})[0] == signature(other, {}, {})[0]
    other["parts"][0]["footprint"] = "A:C"
    assert signature(spec, {}, {})[0] != signature(other, {}, {})[0]


def test_a_package_that_is_split_keeps_what_the_block_was_told():
    assert KEY in bodies._KEPT


# --- from a shell
def test_a_kept_block_is_drawn_again_when_its_names_got_longer(drawn, tmp_path):
    """Names are written where the kept drawing had room for the old ones."""
    _path, out, _got = drawn
    copy = tmp_path / "out"
    shutil.copytree(out, copy)
    spec = json.loads(json.dumps(two_sheets()))
    parts = set(BLOCKS["lamp1"][1])
    net = next(n for n in spec["nets"] if len({r for r, _p in n["nodes"]} - parts) > 0
               and {r for r, _p in n["nodes"]} & parts and "LAMP" in n["name"].upper())
    net["name"] += "_WITH_A_LONG_NAME"
    got = compose_sheets(saved(tmp_path, spec), copy, "lamp", effort="preview", render=False)
    blocks = {b["title"]: b for s in got["sheets"] for b in s.get("blocks", ())}
    assert got["ok"] and not blocks["Lamp 1"].get("reused") and blocks["Lamp 2"].get("reused")


def test_equal_blocks_with_names_of_any_length_all_get_a_drawing(monkeypatch):
    """Two of three are drawn, for neither has room for the other's names; the third takes the one
    that has room for its own, whichever was kept last."""
    def job(ref, *names):
        nets = [{"name": n, "nodes": [[ref, str(k)]]} for k, n in enumerate(names)]
        return SimpleNamespace(sign="same", sheet="s", title=ref, refs={ref: 0}, block=ref,
                               nets={n: k for k, n in enumerate(names)}, spec={"nets": nets})

    jobs = [job("R1", "A_LONG_NAME", "B"), job("R2", "C", "D_VERY_LONG_NAME"),
            job("R3", "E_LONG", "F")]
    calls = []
    monkeypatch.setattr(project, "draw_all", lambda blocks, _n: calls.append(blocks) or [
        {"block": b, "result": "drawn", "cut_short": None, "seconds": 1.0} for b in blocks])
    store = project.Store()
    for _ in range(2):
        rows, _spent = project._drawn(jobs, {j.sheet: j.sheet for j in jobs},
                                      project.Options(), store, set())
        assert [r["result"] for r in rows.values()] == ["drawn"] * 3
    assert [sorted(c) for c in calls] == [["R1", "R2"], []]


def test_a_kept_block_still_says_which_texts_touch(monkeypatch):
    def job(ref, net):
        return SimpleNamespace(sign="same", sheet="s", title=ref, refs={ref: 0}, nets={net: 0},
                               block=f"{ref} / {net}", spec={"nets": [{"name": net, "nodes": []}]})

    calls = []
    monkeypatch.setattr(project, "draw_all", lambda blocks, _n: calls.extend(blocks) or [
        {"block": b, "result": "drawn", "cut_short": None, "seconds": 1.0, "text": "",
         "texts": [f"{b} = 0.5 x"]} for b in blocks])
    store = project.Store()
    for _ in range(2):  # the second call finds both in the store
        jobs = [job("R1", "SDA_A"), job("R12", "SDA_AB")]
        rows, _spent = project._drawn(jobs, {j.sheet: j.sheet for j in jobs},
                                      project.Options(), store, set())
        assert [r["texts"] for r in rows.values()] == [
            ["R1 / SDA_A = 0.5 x"], ["R12 / SDA_AB = 0.5 x"]]
    assert calls == ["R12 / SDA_AB"]


def test_no_frame_reaches_into_the_title_block():
    """KiCad's own is 120 mm wide and 44 mm high in the corner of the page, its border counted."""
    for low in (110.0, 118.0, 122.0, 135.0):
        sizes = [(162.6, 30.0), (166.0, low)]
        paper, spots = pack(sizes)
        w, h = next((w, h) for name, w, h in PAPERS if name == paper)
        assert not any(x + bw > w - 120 and y + bh > h - 44
                       for (x, y), (bw, bh) in zip(spots, sizes, strict=True))


def test_a_declared_block_of_pull_ups_stays_a_block(tmp_path):
    spec = two_sheets()
    rail = next(n for n in spec["nets"] if ["U2", "1"] in [list(x) for x in n["nodes"]])
    mine = [n for n in spec["nets"] if n is not rail and "GND" not in n["name"]
            and any(r == "U2" for r, _p in n["nodes"])][:3]
    refs = [f"R{90 + k}" for k in range(len(mine))]
    for ref, net in zip(refs, mine, strict=True):
        spec["parts"].append({**_part(spec, "R5"), "ref": ref})
        net["nodes"].append([ref, "1"])
        rail["nodes"].append([ref, "2"])
    spec["clusters"].append({"name": "pulls", "title": "Pull-ups", "parts": refs})
    got = check_sheets(saved(tmp_path, spec))
    titles = {b["title"]: b["parts"] for s in got["sheets"] for b in s["blocks"]}
    assert len(refs) == 3 and titles["Pull-ups"] == 3


def _wired(nets, sheet="main"):
    refs = sorted({r for on in nets.values() for r, _p in on})
    return {"parts": [{"ref": r, "value": "4.7" if r == "R9" else "10k", "sheet": sheet,
                       "symbol": "Device:R", "footprint": "0603"} for r in refs],
            "nets": [{"name": n, "nodes": [list(x) for x in on]} for n, on in nets.items()]}


def test_a_supply_with_an_output_on_it_gets_no_flag(monkeypatch):
    """KiCad reports a power output (the flag) that meets an output, and is right to."""
    types = {("U1", "1"): "output", ("U2", "1"): "power_in", ("U3", "1"): "power_in"}
    monkeypatch.setattr(between, "pin_type_lookup", lambda *_a: lambda r, p: types.get((r, p)))
    spec = {"parts": [{"ref": r, "value": "X", "footprint": "0603"} for r in ("U1", "U2", "U3")],
            "nets": [{"name": "+3V3", "nodes": [["U1", "1"], ["U2", "1"], ["U3", "1"]]}]}
    where, rank = {"U1": "a", "U2": "a", "U3": "b"}, {"a": 0, "b": 1}.get
    before = {"b": {"+3V3": True}}
    assert between.rail_flags(spec, where, {}, before, rank) == {
        "a": {"+3V3": False}, "b": {"+3V3": False}}
    types["U1", "1"] = "passive"
    assert between.rail_flags(spec, where, {"+3V3": "P"}, {}, rank) == {
        "a": {"+3V3": True}, "b": {"+3V3": False}}


def test_a_net_name_loses_its_sheet_and_keeps_its_own_slash():
    spec = _wired({"main/TX": [("R1", "1"), ("R2", "1")], "VPP/MCLR": [("R1", "2"), ("R3", "1")],
                   "TX2/RX2": [("R2", "2"), ("R3", "2")]})
    assert [n["name"] for n in without_paths(spec)["nets"]] == ["TX", "VPP_MCLR", "TX2_RX2"]


def test_a_supply_behind_a_small_resistor_comes_from_that_resistor():
    many = [(f"R{k}", "1") for k in range(1, 6)]
    spec = _wired({"+3V3": [*many, ("R9", "1")], "+3V3_OUT": [("R9", "2"), ("R8", "1")]})
    assert any("+3V3_OUT from R9" in line
               for line in power_map(Circuit(spec), dict.fromkeys(("R1", "R8", "R9"), "main")))


def test_the_command_has_both_tools_and_their_exit_codes(tmp_path):
    def run(spec):
        path = saved(tmp_path, spec)
        # kicad_mcp puts the packages of this checkout on the path
        call = [sys.executable, "-c", "from kicad_mcp.command import main; main()",
                "check_sheets", path]
        return subprocess.run(call, capture_output=True, text=True, check=False,
                              cwd=Path(__file__).parents[1])

    good = run(two_sheets())
    assert good.returncode == 0, good.stdout + good.stderr
    spec = two_sheets()
    _no_block(spec)
    bad = run(spec)
    assert bad.returncode != 0 and "D2" in bad.stdout, bad.stdout + bad.stderr


def test_asking_the_rule_layout_for_a_hierarchy_is_answered():
    """#766: ``build_project(sheet_layout="rule")`` on several sheets used to say nothing."""
    from types import SimpleNamespace

    from silkrein.authoring.authoring.sheet_layout import several_sheets, with_sheet_layout
    asked = with_sheet_layout({}, several_sheets(SimpleNamespace(sheet_layout="rule"), 3))
    assert "compose_sheets" in asked["warnings"][0]
    assert "warnings" not in with_sheet_layout(
        {}, several_sheets(SimpleNamespace(sheet_layout="auto"), 3))


# --- found by the last review of the first version
@pytest.mark.parametrize(("value", "farads"), [
    ("4u7", 4.7e-6), ("2n2", 2.2e-9), ("4n7 50V", 4.7e-9), ("4.7uF", 4.7e-6), ("0.1", 0.1),
    ("10uF 25V", 10e-6), ("1uF/16V", 1e-6), ("4.7\u00b5F", 4.7e-6), ("4.7\u03bcF", 4.7e-6),
    ("100", None), ("10 25V", None), ("GRM188R71", None), ("2N3904", None),
])
def test_the_size_of_a_capacitor_is_read(value, farads):
    got = capacitors.farads(value)
    assert got is None if farads is None else got == pytest.approx(farads)


def test_a_drawing_is_copied_when_the_new_nets_could_not_be_compared(drawn, monkeypatch, tmp_path):
    path, out, _got = drawn
    for old in out.iterdir():
        if old.is_file():
            shutil.copy2(old, tmp_path / old.name)
    monkeypatch.setattr(compose, "_netlist", lambda *_a: {"checked": False, "reason": "no"})
    spec = json.loads(Path(path).read_text())
    spec["sheets"][0]["title"] = "Another title"
    (tmp_path / "in").mkdir()
    got = compose_sheets(saved(tmp_path / "in", spec), tmp_path, "lamp", effort="preview",
                         render=False)
    assert not got["ok"] and "do not use" in got["next"]
    told = next(w for w in got["warnings"] if w["code"] == "backed_up")
    assert "power" in {k.split(".")[0] for k in told["about"]}
    assert "could not be compared" in told["message"]


def _with_buttons():
    """A block "Buttons" with a part that is no button; the buttons go to the controller alone."""
    spec = two_sheets()
    more = written("SW1 | A | Switch:SW_Push\nSW2 | B | Switch:SW_Push\nC9 | 100nF",
                   "SW_A: SW1.1\nSW_B: SW2.1")
    spec["parts"] += [p | {"sheet": "control"} for p in more["parts"]]
    spec["nets"] += [{"name": "SW_A", "nodes": [["SW1", "1"], ["U2", "4"]]},
                     {"name": "SW_B", "nodes": [["SW2", "1"], ["U2", "5"]]}]
    supplies = {"GND": [["SW1", "2"], ["SW2", "2"], ["C9", "2"]], "+3V3": [["C9", "1"]]}
    for name, pins in supplies.items():
        next(n for n in spec["nets"] if n["name"] == name)["nodes"] += pins
    spec["clusters"].append({"name": "keys", "title": "Buttons", "parts": ["SW1", "SW2", "C9"]})
    return spec


def test_a_block_that_a_rule_makes_gets_a_name_of_its_own(tmp_path):
    got = check_sheets(saved(tmp_path, _with_buttons()))
    titles = [b["title"] for s in got["sheets"] for b in s["blocks"]]
    assert got["ok"] and len(titles) == len(set(titles))
    drawn = compose_sheets(tmp_path / "spec.json", tmp_path / "out", "lamp", effort="preview",
                           render=False)
    assert drawn["ok"] and check_sheets(drawn["spec_as_drawn"])["errors"] == []


def test_a_further_page_does_not_take_the_name_of_another_sheet():
    """Sheet ``amp`` is too full for one page, and the division has a sheet ``amp_p1``."""
    names = [("amp", "a"), ("amp", "b"), ("amp_p1", "c")]
    rows = {k: {"result": "drawn", "block": b, "ink": (0, 0, 250, 180)}
            for k, (_s, b) in enumerate(names)}
    work = [{"sheet": s, "block": b, "signals": []} for s, b in names]
    more = further.further_sheets(work, rows, {"amp": "amp", "amp_p1": "amp_p1"}, "A4")
    assert set(more["to"].values()) == {"amp_p2", "amp_p3"}
    function = {"amp_p1": "amp_p1"} | more["function"]
    assert [further.title_of(s, function, {"amp": "Amplifier"})
            for s in ("amp_p1", "amp_p2", "amp_p3")] == [
                "amp_p1", "Amplifier (1 of 2)", "Amplifier (2 of 2)"]


def test_a_sheet_asked_for_does_not_bring_one_with_a_similar_name(tmp_path):
    spec = two_sheets()
    for p in spec["parts"]:
        p["sheet"] = {"power": "amp", "control": "amp_p2"}[p["sheet"]]
    spec["sheets"] = [{"name": "amp"}, {"name": "amp_p2"}]
    got = compose_sheets(saved(tmp_path, spec), tmp_path / "out", "lamp", sheets=["amp"],
                         effort="preview", render=False)
    assert not (tmp_path / "out" / "amp_p2.kicad_sch").exists()
    assert (tmp_path / "out" / "amp.kicad_sch").exists() and got["parts_not_drawn"]
