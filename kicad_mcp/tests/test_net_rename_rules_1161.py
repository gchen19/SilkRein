"""#1161: a net the board sync renames keeps its net class and its custom rules.

The first part needs no kicad-cli: the netlist is given, the board is one of the
SR-1905 pair, and the files the sync leaves are read back. The last test builds a project
and asks KiCad's rule engine for the class of each pad.
"""
from __future__ import annotations

import json
import re
import shutil
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
from silkrein.authoring.authoring.board_keep import BoardEditedError, guard_edited_board
from silkrein.core.authoring.board_record import read_record, record_path, sha256, write_record
from silkrein.core.authoring.dru_build_rules import users_rules
from silkrein.core.authoring.net_constraints import CONSTRAINTS_VAR, project_net_constraints
from silkrein.layout.authoring.pcb import board_schematic_sync as bss
from silkrein.layout.authoring.pcb import net_rename_rules as nrr
from silkrein.layout.authoring.pcb import schematic_parity_sync as sps

DATA = Path(__file__).parent / "datasets" / "net_dialects_1905"
PAIR = ('(rule "pair_gap_Y"\n\t(condition "A.NetName == \'Y\' && B.NetName == \'Z\'")\n'
        "\t(constraint diff_pair_gap (min 0.2mm)))")
USERS = ('(rule "mine"\n\t(condition "A.NetName != \'Y\' && A.NetClass == \'Y\'")\n'
         "\t(constraint clearance (min 0.3mm)))")


def _project(folder: Path) -> Path:
    """A board with nets W, Y and Z, rules for them, and a build's record. One net class
    is called like a net."""
    pcb = folder / "b.kicad_pcb"
    shutil.copy(DATA / "boxed_pad_routed.emitted.kicad_pcb", pcb)
    pcb.with_suffix(".kicad_sch").write_text("(kicad_sch)\n")
    pcb.with_suffix(".kicad_pro").write_text(json.dumps({
        "net_settings": {
            "classes": [{"name": n} for n in ("Default", "Y", "Pair", "Power")],
            "netclass_patterns": [{"pattern": "Y", "netclass": "Y"},
                                  {"pattern": "Z", "netclass": "Pair"},
                                  {"pattern": "W", "netclass": "Power"}],
            "netclass_assignments": {"Y": ["Extra"]}, "net_colors": None},
        "text_variables": {CONSTRAINTS_VAR: json.dumps(
            {"Y": {"diff_pair_with": "Z"}, "Z": {"diff_pair_with": "Y"}})},
    }, indent=2) + "\n")
    dru = pcb.with_suffix(".kicad_dru")
    dru.write_text(f"(version 1)\n{PAIR}\n{USERS}\n")
    write_record(pcb, {"files": {p.name: sha256(p) for p in (
        pcb, pcb.with_suffix(".kicad_pro"), dru)}, "dru_rules": [PAIR]})
    return pcb


def _sync(monkeypatch, pcb: Path, names: dict[str, str], **kw) -> dict:
    """Sync ``pcb`` to a schematic whose nets are the board's, but for ``names``."""
    pins: dict[str, list] = {}
    for pin, nets in sps.read_board_pad_nets(pcb.read_text()).items():
        net = next(iter(nets))
        pins.setdefault(names.get(net, net), []).append(pin)
    root = ET.Element("export")
    for ref in sorted({r for on in pins.values() for r, _ in on}):
        ET.SubElement(root, "comp", ref=ref)
    for name, on in pins.items():
        net = ET.SubElement(root, "net", name=name)
        for ref, pin in on:
            ET.SubElement(net, "node", ref=ref, pin=pin)
    monkeypatch.setattr(sps, "export_netlist", lambda _sch: root)
    got = bss.sync_board_file(pcb, verify=False, **kw)
    assert got["ok"], got
    return got


def _settings(pcb: Path) -> dict:
    return json.loads(pcb.with_suffix(".kicad_pro").read_text())["net_settings"]


def _classes(pcb: Path) -> dict:
    return {p["pattern"]: p["netclass"] for p in _settings(pcb)["netclass_patterns"]}


def _files(folder: Path) -> dict:
    return {p.name: p.read_bytes() for p in folder.iterdir()}


def test_the_class_and_the_rules_follow_a_renamed_net(tmp_path, monkeypatch):
    pcb = _project(tmp_path)
    got = _sync(monkeypatch, pcb, {"Y": "/IO/Y"}, in_place=True)
    assert _classes(pcb) == {"/IO/Y": "Y", "Z": "Pair", "W": "Power"}
    assert [c["name"] for c in _settings(pcb)["classes"]] == ["Default", "Y", "Pair", "Power"]
    assert _settings(pcb)["netclass_assignments"] == {"/IO/Y": ["Extra"]}
    assert project_net_constraints(pcb) == {
        "/IO/Y": {"diff_pair_with": "Z"}, "Z": {"diff_pair_with": "/IO/Y"}}
    rules = pcb.with_suffix(".kicad_dru").read_text()
    assert re.findall(r"NetName .= '([^']*)'", rules) == ["/IO/Y", "Z", "/IO/Y"]
    assert "A.NetClass == 'Y'" in rules
    assert got["rules_carried"] == [{"file": "b.kicad_pro", "nets": ["Y"]},
                                    {"file": "b.kicad_dru", "nets": ["Y"]}]
    assert not [w for w in got["warnings"] if "kicad_pro" in w]


def test_the_next_build_finds_no_edit_in_its_rules_and_keeps_them_with_the_board(
        tmp_path, monkeypatch):
    """Changed for #1299 (owner's decision of 2027-01-01). This test held that the rule files
    are no edits, so only the board got a ``.bak``: put back, it was under the rules of the
    next build, which name the net as the spec does. They are still no edits, and are now
    copied with the board all the same."""
    pcb = _project(tmp_path)
    _sync(monkeypatch, pcb, {"Y": "/IO/Y"}, in_place=True)
    left = users_rules(pcb)
    assert '"mine"' in left and "pair_gap" not in left
    files = read_record(pcb)["files"]
    for ext in (".kicad_pro", ".kicad_dru"):
        side = pcb.with_suffix(ext)
        assert files[side.name] == sha256(side)
    with pytest.raises(BoardEditedError) as refused:
        guard_edited_board("refuse", pcb, pcb.with_suffix(".kicad_pro"))
    assert [Path(e["file"]).name for e in refused.value.edited] == ["b.kicad_pcb"]
    synced = _files(tmp_path)
    kept = guard_edited_board("backup", pcb, pcb.with_suffix(".kicad_pro"))
    assert [(Path(e["file"]).name, e.get("kept_with")) for e in kept] == [
        ("b.kicad_pcb", None), ("b.kicad_pro", "b.kicad_pcb"), ("b.kicad_dru", "b.kicad_pcb")]
    for entry in kept:
        assert Path(entry["backup"]).read_bytes() == synced[Path(entry["file"]).name]
    assert len({e["backup"].split(".")[-2] for e in kept}) == 1         # one stamp


def test_an_edit_made_before_the_sync_stays_an_edit(tmp_path, monkeypatch):
    pcb = _project(tmp_path)
    pro = pcb.with_suffix(".kicad_pro")
    built = read_record(pcb)["files"][pro.name]
    pro.write_text(pro.read_text().replace('"Extra"', '"Mine"'))
    _sync(monkeypatch, pcb, {"Y": "/IO/Y"}, in_place=True)
    assert _settings(pcb)["netclass_assignments"] == {"/IO/Y": ["Mine"]}
    assert read_record(pcb)["files"][pro.name] == built != sha256(pro)


def test_two_nets_that_swap_their_names_swap_their_rules(tmp_path, monkeypatch):
    pcb = _project(tmp_path)
    got = _sync(monkeypatch, pcb, {"Y": "Z", "Z": "Y"}, in_place=True)
    assert _classes(pcb) == {"Z": "Y", "Y": "Pair", "W": "Power"}
    assert "A.NetName == 'Z' && B.NetName == 'Y'" in pcb.with_suffix(".kicad_dru").read_text()
    assert _settings(pcb)["netclass_assignments"] == {"Z": ["Extra"]}
    assert got["warnings"] == []


def test_a_dry_run_changes_no_file_and_says_what_would_follow(tmp_path, monkeypatch):
    pcb = _project(tmp_path)
    before = _files(tmp_path)
    got = _sync(monkeypatch, pcb, {"Y": "/IO/Y"})
    assert got["written"] is None and _files(tmp_path) == before
    assert [r["file"] for r in got["rules_carried"]] == ["b.kicad_pro", "b.kicad_dru"]


def test_a_copy_gets_the_new_names_and_the_input_keeps_the_old(tmp_path, monkeypatch):
    pcb = _project(tmp_path)
    before = _files(tmp_path)
    out = tmp_path / "out" / "c.kicad_pcb"
    got = _sync(monkeypatch, pcb, {"Y": "/IO/Y"}, out_pcb=out)
    assert all((tmp_path / name).read_bytes() == data for name, data in before.items())
    assert _classes(out) == {"/IO/Y": "Y", "Z": "Pair", "W": "Power"}
    assert "pair_gap" not in users_rules(out) and '"mine"' in users_rules(out)
    assert [r["file"] for r in got["rules_carried"]] == ["c.kicad_pro", "c.kicad_dru"]


def test_a_rule_file_that_stood_beside_the_copy_is_left_and_named(tmp_path, monkeypatch):
    pcb = _project(tmp_path)
    out = tmp_path / "out" / "c.kicad_pcb"
    out.parent.mkdir()
    theirs = out.with_suffix(".kicad_dru")
    theirs.write_text(USERS)
    got = _sync(monkeypatch, pcb, {"Y": "/IO/Y"}, out_pcb=out)
    assert theirs.read_text() == USERS and not record_path(out).exists()
    assert [r["file"] for r in got["rules_carried"]] == ["c.kicad_pro"]
    assert [w for w in got["warnings"] if "c.kicad_dru still names Y" in w]


def test_a_merged_net_keeps_the_class_of_the_net_that_stays(tmp_path, monkeypatch):
    pcb = _project(tmp_path)
    got = _sync(monkeypatch, pcb, {"W": "Z"}, in_place=True)
    assert got["sync"]["nets_merged"] and got["rules_carried"] == []
    assert _classes(pcb)["Z"] == "Pair"
    (warned,) = [w for w in got["warnings"] if "merged" in w]
    assert "W (net class Power)" in warned and "Pair" in warned


def test_nets_of_one_class_merge_without_a_word(tmp_path, monkeypatch):
    pcb = _project(tmp_path)
    pro = pcb.with_suffix(".kicad_pro")
    pro.write_text(pro.read_text().replace('"netclass": "Power"', '"netclass": "Pair"'))
    assert _sync(monkeypatch, pcb, {"W": "Z"}, in_place=True)["warnings"] == []


def test_a_pattern_for_several_nets_is_left_and_the_lost_net_is_named(tmp_path, monkeypatch):
    pcb = _project(tmp_path)
    pro, dru = pcb.with_suffix(".kicad_pro"), pcb.with_suffix(".kicad_dru")
    pro.write_text(pro.read_text().replace('"pattern": "W"', '"pattern": "W*"'))
    dru.write_text(dru.read_text() + USERS.replace("mine", "wild").replace("'Y'", "'W?*'", 1)
                   + USERS.replace("mine", "wild2").replace("'Y'", "'?'", 1))
    got = _sync(monkeypatch, pcb, {"W": "HEATER"}, in_place=True)
    assert "W*" in _classes(pcb)
    said = " ".join(got["warnings"])
    assert "HEATER was in net class Power as W and is in Default now" in said
    assert "'?' no longer holds for W" in said and "'W?*'" not in said


def test_a_class_the_new_name_already_had_is_not_hidden(tmp_path, monkeypatch):
    pcb = _project(tmp_path)
    pro = pcb.with_suffix(".kicad_pro")
    doc = json.loads(pro.read_text())
    doc["net_settings"]["netclass_patterns"].append({"pattern": "NEW", "netclass": "Pair"})
    pro.write_text(json.dumps(doc))
    got = _sync(monkeypatch, pcb, {"W": "NEW"}, in_place=True)
    assert [w for w in got["warnings"] if "Pair + Power" in w]


def test_a_project_that_cannot_be_read_is_left_and_named(tmp_path, monkeypatch):
    pcb = _project(tmp_path)
    pro = pcb.with_suffix(".kicad_pro")
    pro.write_text(broken := pro.read_text()[:-20])
    got = _sync(monkeypatch, pcb, {"W": "HEATER"}, in_place=True)
    assert pro.read_text() == broken
    assert [w for w in got["warnings"] if "b.kicad_pro still names W" in w]


def test_a_cut_list_says_how_many_it_left_out():
    assert nrr.named(["A", "B"]) == "A, B"
    assert nrr.named(map(str, range(15))).endswith("10, 11 and 3 more")


def test_a_name_with_quotes_is_carried_in_both_files():
    old, new = 'P"Q', "O'N\\E"
    text, done = nrr.carried(".kicad_pro", json.dumps(
        {"net_settings": {"netclass_patterns": [{"pattern": old, "netclass": "Ω"}]}},
        ensure_ascii=False), {old: new})
    assert done == {old} and "Ω" in text
    assert json.loads(text)["net_settings"]["netclass_patterns"][0]["pattern"] == new
    from silkrein.core.sexpr import dru_literal
    text, done = nrr.carried(
        ".kicad_dru", f"\"A.NetName == '{dru_literal(old)}'\"", {old: new})
    assert (text, done) == (f"\"A.NetName == '{dru_literal(new)}'\"", {old})


# --- KiCad's own answer ------------------------------------------------------------

def _kicads_classes(pcb: Path, folder: Path) -> dict[str, str]:
    """``{pad: class}`` of the 2 A net, from a rule per class that every pad breaks."""
    from silkrein.core.drc import run_drc
    from silkrein.core.run_report import read_report

    folder.mkdir()
    probe = folder / "q.kicad_pcb"
    for ext in (".kicad_pcb", ".kicad_pro"):
        shutil.copy(pcb.with_suffix(ext), probe.with_suffix(ext))
    names = [c["name"] for c in _settings(pcb)["classes"] if c["name"] != "Default"]
    probe.with_suffix(".kicad_dru").write_text("(version 1)\n" + "".join(
        f'(rule "class={n}" (constraint hole_size (min 50mm)) '
        f"(condition \"A.hasNetclass('{n}')\"))\n" for n in names))
    out = {}
    for v in read_report(run_drc(probe, schematic_parity=False))["violations"]:
        cls = re.search(r"class=([^']*)'", v["description"])
        for item in v["items"] if cls else ():
            if m := re.search(r"pad (\S+) \[.*\] of (J\d)\b", item["description"], re.IGNORECASE):
                out[f"{m[2]}.{m[1]}"] = cls[1]
    return out


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")
def test_a_2_a_net_keeps_its_class_through_a_rename_and_a_rebuild(tmp_path):
    """The last part was changed for #1299 (owner's decision of 2027-01-01): it held that the
    rebuild speaks of the board only. The board it kept has the net HOT, and the rules
    beside it after the rebuild know HEATER, so the 2 A net of a restored board was in
    ``Default``."""
    from silkrein.authoring.authoring.project_builder import build_project

    header = {"footprint": "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical",
              "symbol": "Connector_Generic:Conn_01x04"}
    spec = {
        "parts": [{"ref": r, "value": r, **header} for r in ("J1", "J2")],
        "nets": [{"name": "HEATER", "current_a": 2.0, "nodes": [["J1", "1"], ["J2", "1"]]},
                 {"name": "USB_D+", "nodes": [["J1", "2"], ["J2", "2"]]},
                 {"name": "USB_D-", "nodes": [["J1", "3"], ["J2", "3"]]},
                 {"name": "GND", "nodes": [["J1", "4"], ["J2", "4"]]}],
        "board": {"size_mm": [50, 30], "fab_profile": "jlcpcb_2layer"}}
    folder = tmp_path / "p"
    options = {"project_name": "p", "place_board": True, "length_match": True}
    assert build_project(spec, folder, **options)["ok"]
    pcb = folder / "p.kicad_pcb"
    built = _kicads_classes(pcb, tmp_path / "q1")
    assert built["J1.1"].startswith("Current_") and built["J1.2"] != built["J1.1"]

    def nets() -> list[str]:
        return [next(iter(sps.read_board_pad_nets(pcb.read_text())[("J1", n)]))
                for n in ("1", "2", "3")]

    sch = pcb.with_suffix(".kicad_sch")
    text = sch.read_text()
    for old, new in (("HEATER", "HOT"), ("USB_D+", "HOST_D+"), ("USB_D-", "HOST_D-")):
        assert f'"{old}"' in text
        text = text.replace(f'"{old}"', f'"{new}"')
    sch.write_text(text)
    before = _files(folder)
    assert bss.sync_board_file(pcb)["changed"] and _files(folder) == before
    got = bss.sync_board_file(pcb, in_place=True)
    assert got["ok"] and [n.rsplit("/", 1)[-1] for n in nets()] == ["HOT", "HOST_D+", "HOST_D-"]
    assert _kicads_classes(pcb, tmp_path / "q2") == built
    assert got["drc_delta"]["totals"]["net"] <= 0

    def dead() -> list[str]:
        named = re.findall(r"NetName == '([^']*)'", pcb.with_suffix(".kicad_dru").read_text())
        assert named
        return sorted(n for n in named if f'"{n}"' not in pcb.read_text())

    assert dead() == []
    synced = _files(folder)
    again = build_project(spec, folder, schematic=False, **options)
    assert again["ok"] and dead() == []
    said = [w for w in again["warnings"] if "edited outside" in w or "rules of your own" in w]
    assert not [w for w in said if "p.kicad_pcb" not in w]
    kept = {Path(e["file"]).name: Path(e["backup"]) for e in again["board_preserved"]}
    assert sorted(kept) == ["p.kicad_dru", "p.kicad_pcb", "p.kicad_pro"]
    assert sum("Restore the two together" in w for w in again["warnings"]) == 2
    for name, copy in kept.items():
        assert copy.read_bytes() == synced[name] != (folder / name).read_bytes()
        shutil.copy(copy, folder / name)
    assert dead() == [] and _kicads_classes(pcb, tmp_path / "q3") == built


# --- a net split off another (#1245) -------------------------------------------------

def _split(monkeypatch, pcb: Path, moved: dict[tuple[str, str], str], **kw) -> dict:
    """Sync ``pcb`` to a schematic that has the board's nets, but for the pins in ``moved``."""
    root = ET.Element("export")
    pins: dict[str, list] = {}
    for pin, nets in sps.read_board_pad_nets(pcb.read_text()).items():
        pins.setdefault(moved.get(pin, next(iter(nets))), []).append(pin)
    for ref in sorted({r for on in pins.values() for r, _ in on}):
        ET.SubElement(root, "comp", ref=ref)
    for name, on in pins.items():
        net = ET.SubElement(root, "net", name=name)
        for ref, pin in on:
            ET.SubElement(net, "node", ref=ref, pin=pin)
    monkeypatch.setattr(sps, "export_netlist", lambda _sch: root)
    got = bss.sync_board_file(pcb, verify=False, **kw)
    assert got["ok"], got
    return got


def _lost(got: dict) -> list[str]:
    return [w for w in got["warnings"] if "as part of" in w]


def test_a_net_split_off_another_is_said_to_have_lost_its_class(tmp_path, monkeypatch):
    pcb = _project(tmp_path)
    pro = pcb.with_suffix(".kicad_pro").read_bytes()
    dry = _split(monkeypatch, pcb, {("R2", "2"): "W_NEW"})
    got = _split(monkeypatch, pcb, {("R2", "2"): "W_NEW"}, in_place=True)
    (said,) = _lost(got)
    assert _lost(dry) == [said]
    assert "W_NEW was in net class Power as part of W and is in Default now" in said
    assert "b.kicad_pro" in said
    assert pcb.with_suffix(".kicad_pro").read_bytes() == pro        # named, not carried


def test_a_net_split_in_two_new_ones_names_both(tmp_path, monkeypatch):
    pcb = _project(tmp_path)
    (said,) = _lost(_split(monkeypatch, pcb, {("R1", "2"): "W_A", ("R2", "2"): "W_B"}))
    assert said.startswith("W_A, W_B were in net class Power as part of W and are in Default")


@pytest.mark.parametrize("to", ["Z", "unconnected-(R2-Pad2)"])
def test_a_pad_that_joins_a_net_or_is_left_alone_is_no_split(tmp_path, monkeypatch, to):
    got = _split(monkeypatch, _project(tmp_path), {("R2", "2"): to})
    assert got["sync"]["pads_renetted"] and not _lost(got)


def test_a_split_net_whose_class_is_the_same_is_not_named(tmp_path, monkeypatch):
    pcb = _project(tmp_path)
    pro = pcb.with_suffix(".kicad_pro")
    pro.write_text(pro.read_text().replace('"pattern": "W"', '"pattern": "W*"'))
    assert not _lost(_split(monkeypatch, pcb, {("R2", "2"): "W_NEW"}))


def test_a_net_split_off_one_with_no_class_is_not_named(tmp_path, monkeypatch):
    pcb = _project(tmp_path)
    pro = pcb.with_suffix(".kicad_pro")
    pro.write_text(pro.read_text().replace('"netclass": "Power"', '"netclass": "Default"'))
    assert not _lost(_split(monkeypatch, pcb, {("R2", "2"): "W_NEW"}))


# --- the rules of a project with the schematic's name (#1247) --------------------------

def _borrowed(folder: Path) -> tuple[Path, Path]:
    """A board ``b`` with no rule file, a schematic ``a`` that has both."""
    pcb = _project(folder)
    for ext in (".kicad_pro", ".kicad_dru", ".kicad_sch"):
        pcb.with_suffix(ext).rename(folder / f"a{ext}")
    record_path(pcb).unlink()
    return pcb, folder / "a.kicad_sch"


def _unchanged(got: dict) -> list[str]:
    return [w for w in got["warnings"] if "was not changed" in w]


@pytest.mark.parametrize("in_place", [False, True])
def test_names_changed_only_for_the_grading_are_said(tmp_path, monkeypatch, in_place):
    pcb, sch = _borrowed(tmp_path)
    before = {n: d for n, d in _files(tmp_path).items() if n != pcb.name}
    got = _sync(monkeypatch, pcb, {"W": "HOT", "Y": "/IO/Y"}, sch_path=sch, in_place=in_place)
    assert got["rules_carried"] == []
    assert {n: d for n, d in _files(tmp_path).items() if n != pcb.name} == before
    pro, dru = _unchanged(got)
    assert pro.startswith("a.kicad_pro") and "names W, Y" in pro
    assert dru.startswith("a.kicad_dru") and "names Y" in dru
    assert "drc_after" not in pro                                    # nothing was graded


def test_only_the_file_the_board_lacks_is_said(tmp_path, monkeypatch):
    pcb, sch = _borrowed(tmp_path)
    shutil.copy(tmp_path / "a.kicad_pro", pcb.with_suffix(".kicad_pro"))
    got = _sync(monkeypatch, pcb, {"Y": "/IO/Y"}, sch_path=sch, in_place=True)
    assert got["rules_carried"] == [{"file": "b.kicad_pro", "nets": ["Y"]}]
    (said,) = _unchanged(got)
    assert said.startswith("a.kicad_dru")


def test_a_split_net_is_named_from_the_schematics_project_too(tmp_path, monkeypatch):
    pcb, sch = _borrowed(tmp_path)
    (said,) = _lost(_split(monkeypatch, pcb, {("R2", "2"): "W_NEW"}, sch_path=sch))
    assert "a.kicad_pro" in said


def test_a_sync_that_renames_nothing_says_nothing_of_them(tmp_path, monkeypatch):
    pcb, sch = _borrowed(tmp_path)
    assert _sync(monkeypatch, pcb, {}, sch_path=sch)["warnings"] == []


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")
def test_the_graded_sync_says_which_rules_drc_after_used(tmp_path):
    from silkrein.authoring.authoring.project_builder import build_project

    header = {"footprint": "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical",
              "symbol": "Connector_Generic:Conn_01x04"}
    spec = {"parts": [{"ref": r, "value": r, **header} for r in ("J1", "J2")],
            "nets": [{"name": n, "nodes": [["J1", str(i)], ["J2", str(i)]],
                      **({"current_a": 2.0} if n == "HEATER" else {})}
                     for i, n in enumerate(("HEATER", "X", "Y", "GND"), 1)],
            "board": {"size_mm": [50, 30], "fab_profile": "jlcpcb_2layer"}}
    folder = tmp_path / "p"
    assert build_project(spec, folder, project_name="a", place_board=True)["ok"]
    pcb, sch = folder / "b.kicad_pcb", folder / "a.kicad_sch"
    (folder / "a.kicad_pcb").rename(pcb)
    sch.write_text(sch.read_text().replace('"HEATER"', '"HOT"'))
    pro = sch.with_suffix(".kicad_pro").read_bytes()
    got = bss.sync_board_file(pcb, sch)
    assert got["sync"]["nets_renamed"] and got["rules_carried"] == []
    (said,) = [w for w in got["warnings"] if w.startswith("a.kicad_pro")]
    assert "HEATER" in said and "drc_after was graded" in said
    assert sch.with_suffix(".kicad_pro").read_bytes() == pro
