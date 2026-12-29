"""#798 — the rules a build wrote into the ``.kicad_dru`` must not outlive the spec.

Rebuilt in the same directory from a spec that no longer asks for them, a build's
keep-out, crosstalk, length, pair, impedance, isolation and peg rules stayed in force.
And a build that did write rules replaced the whole file, the user's rules with it.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest
from silkrein.core.authoring.dru_build_rules import rule_names, write_build_rules
from silkrein.core.authoring.dru_owned_rule import HEADER
from silkrein.core.authoring.own_npth_rule import merge_own_npth_rules, own_npth_dru_rules

from kicad_mcp.authoring import project_builder as pb

PLAIN = {"layers": 2, "fab_profile": "generic_2layer", "size_mm": [60, 60], "origin_mm": [80, 20]}
CI = {**PLAIN, "layers": 4, "fab_profile": "oshpark_4layer", "controlled_impedance": True}
_MINE = '(rule "mine"\n\t(constraint clearance (min 0.3mm)))\n'
_USB_C = "Connector_USB:USB_C_Receptacle_GCT_USB4105-xx-A_16P_TopMnt_Horizontal"
#: jlcpcb_2layer also writes its two component-hole rules (#832)
_JLC_2L = ["via_hole_clearance", "pad_annular_ring", "pad_hole_to_track"]


def _part(ref, footprint, symbol, x, y=50) -> dict:
    return {"ref": ref, "value": "V", "footprint": footprint, "symbol": symbol,
            "at_mm": [x, y], "pcb_at_mm": [x, y]}


def _spec(nets: dict[str, dict], **board) -> dict:
    """Two 8-pin headers joined pin to pin, one net per pin."""
    return {"parts": [_part(r, "PinHeader_1x08", "Connector_Generic:Conn_01x08", x)
                      for r, x in (("J1", 100), ("J2", 130))],
            "nets": [{"name": n, "nodes": [["J1", str(i)], ["J2", str(i)]], **extra}
                     for i, (n, extra) in enumerate(nets.items(), 1)],
            "board": copy.deepcopy({**PLAIN, **board})}


def _keepout(name="ANT", **more) -> dict:
    return _spec({"A": {}, "B": {}}, keepouts=[
        {"name": name, "rect_mm": [85, 25, 95, 35], "allow_nets": ["A"]}], **more)


def _buck() -> dict:
    spec = _spec({})
    spec["parts"] = [_part("U1", "SOIC-8", "Connector_Generic:Conn_01x08", 100),
                     _part("L1", "0805", "Device:L", 110), _part("R1", "0402", "Device:R", 118),
                     _part("R2", "0402", "Device:R", 118, 56)]
    spec["nets"] = [{"name": n, "nodes": nodes} for n, nodes in {
        "VIN": [["U1", "1"]], "SW": [["U1", "2"], ["L1", "1"]],
        "VOUT": [["L1", "2"], ["R1", "1"]], "FB": [["U1", "3"], ["R1", "2"], ["R2", "1"]],
        "GND": [["U1", "4"], ["R2", "2"]]}.items()]
    return spec


def _isolated(declared: bool) -> dict:
    parts = [_part("R1", "0603", "Device:R", 90), _part("R2", "0603", "Device:R", 125),
             _part("U1", "SOIC-8", "Connector_Generic:Conn_01x08", 108)]
    spec = {"parts": parts, "nets": [
        {"name": "MAINS_L", "nodes": [["R1", "1"], ["U1", "1"]]},
        {"name": "MAINS_N", "nodes": [["R1", "2"], ["U1", "2"]]},
        {"name": "SELV_OUT", "nodes": [["U1", "3"], ["R2", "1"]]},
        {"name": "SELV_GND", "nodes": [["U1", "4"], ["R2", "2"]]}]}
    if declared:
        parts[0]["isolation_domain"], parts[1]["isolation_domain"] = "MAINS", "SELV"
        parts[2]["isolation_rating"] = {
            "type": "optocoupler", "insulation": "2xMOPP", "working_voltage_v": 250,
            "sides": [["1", "2"], ["3", "4"]]}
        spec["isolation"] = {"pairs": [{
            "domain_a": "MAINS", "domain_b": "SELV", "working_voltage_v": 250,
            "working_voltage_basis": "rms", "insulation": "2xMOPP"}]}
    return spec


def _pegs(footprint: str) -> dict:
    spec = _spec({"GND": {}, "A": {}})
    spec["parts"].append(_part("J3", footprint, "Connector_Generic:Conn_01x02", 115, 65))
    spec["nets"][0]["nodes"].append(["J3", "A1" if "USB" in footprint else "1"])
    return spec


_AB = {"A": {}, "B": {}}
_BUS = {"USB_D+": {}, "USB_D-": {}, "D0": {}, "D1": {}}
_PLAIN4 = {**CI, "controlled_impedance": False}
#: family: (spec, options, the rules it writes, the spec without them)
FAMILIES = {
    "keep-out": (_keepout(), {}, ["ko_ANT"], _spec(_AB)),
    "switcher": (_buck(), {"switcher_keepouts": True}, ["ko_L1_FB"], _buck()),
    "crosstalk": (_spec({"CLK": {}, "RESET": {}}), {"crosstalk_rules": True},
                  ["xtalk_CLK_RESET"], _spec({"CLK": {}, "RESET": {}})),
    "length match": (_spec(_BUS), {"length_match": True, "bus_groups": {"BUS": ["D0", "D1"]}},
                     ["dp_USB_D_USB_D_", "bus_BUS"], _spec(_BUS)),
    "declared pair": (_spec({"A": {"diff_pair_with": "B"}, "B": {}}), {},
                      ["pair_skew_A_B_1"], _spec(_AB)),
    "max length": (_spec({"A": {"max_length_mm": 40}, "B": {}}), {},
                   ["max_length_A"], _spec(_AB)),
    "impedance": (_spec({"RF": {"impedance_ohm": 50}, "B": {}}, **CI), {},
                  ["z50_RF"], _spec({"RF": {}, "B": {}}, **_PLAIN4)),
    "solved pair": (
        _spec({"USB_D+": {"diff_pair_with": "USB_D-", "impedance_ohm": 90}, "USB_D-": {}}, **CI),
        {}, ["pair_skew_DiffPair_USB_D_USB_D_1", "zdiff90_DiffPair_USB_D_USB_D",
             "pair_gap_DiffPair_USB_D_USB_D", "pair_uncoupled_DiffPair_USB_D_USB_D"],
        _spec({"USB_D+": {}, "USB_D-": {}}, **_PLAIN4)),
    "isolation": (_isolated(True), {},
                  ["iso_clearance_MAINS_SELV", "iso_creepage_MAINS_SELV"], _isolated(False)),
    "pegs": (_pegs(_USB_C), {}, ["own_npth_hole_clearance_J3"], _pegs("PinHeader_1x02")),
    "via hole": (_spec(_AB, fab_profile="jlcpcb_2layer"), {}, _JLC_2L, _spec(_AB)),
}


def _build(out: Path, spec: dict, **kw) -> dict:
    res = pb.build_project(copy.deepcopy(spec), out, project_name="p", **{
        "schematic": False, "place_board": False, **kw})
    assert res["ok"], res.get("error")
    return res


def _dru(out: Path) -> Path:
    return out / "p.kicad_dru"


def _files(out: Path) -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in out.iterdir()
            if p.is_file() and not p.name.endswith("build_status.json")}


def _dru_warnings(res: dict) -> list[str]:
    return [w for w in res.get("warnings") or () if "p.kicad_dru" in w]


# --- through build_project ----------------------------------------------------------

@pytest.mark.parametrize("family", FAMILIES)
def test_a_rebuild_without_the_rule_takes_it_out(tmp_path, family):
    spec, kw, names, without = FAMILIES[family]
    first = _build(tmp_path, spec, **kw)
    if first.get("skipped_parts"):
        pytest.skip(f"stock footprint not installed: {first['skipped_parts']}")
    assert rule_names(_dru(tmp_path).read_text()) == names
    built = _files(tmp_path)

    _build(tmp_path, spec, **kw)
    assert _files(tmp_path) == built                     # nothing changed, nothing moves

    res = _build(tmp_path, without)
    assert not _dru(tmp_path).exists() and res["files"]["dru"] is None
    assert not res.get("board_preserved") and not _dru_warnings(res)

    _build(tmp_path, spec, **kw)
    assert _files(tmp_path) == built                     # as in a new directory


@pytest.mark.parametrize("family", FAMILIES)
def test_the_users_rules_stay_when_ours_go_and_come_back(tmp_path, family):
    spec, kw, names, without = FAMILIES[family]
    _build(tmp_path, spec, **kw)
    dru = _dru(tmp_path)
    if not dru.exists():
        pytest.skip("stock footprint not installed")
    text = dru.read_text() + _MINE
    dru.write_text(text)

    res = _build(tmp_path, spec, **kw)                   # an unchanged board
    assert dru.read_text() == text
    assert not res.get("board_preserved") and not _dru_warnings(res)

    _build(tmp_path, without)
    assert dru.read_text() == HEADER + _MINE
    _build(tmp_path, spec, **kw)
    assert sorted(rule_names(dru.read_text())) == sorted([*names, "mine"])
    assert _MINE in dru.read_text()


def test_a_changed_rule_is_rewritten_beside_the_users(tmp_path):
    _build(tmp_path, _keepout("ANT"))
    dru = _dru(tmp_path)
    dru.write_text(dru.read_text() + _MINE)
    edited = dru.read_text()
    res = _build(tmp_path, _keepout("OTHER"))
    assert rule_names(dru.read_text()) == ["ko_OTHER", "mine"]
    (kept,) = res["board_preserved"]
    assert Path(kept["backup"]).read_text() == edited
    (said,) = _dru_warnings(res)
    assert "left yours" in said and kept["backup"] in said


def test_a_rule_of_ours_somebody_edited_is_theirs(tmp_path):
    _build(tmp_path, _keepout())
    dru = _dru(tmp_path)
    edited = dru.read_text().replace("disallow track via", "disallow track")
    assert edited != dru.read_text()
    dru.write_text(edited)
    res = _build(tmp_path, _keepout())
    assert dru.read_text() == edited
    assert any("ko_ANT" in w and "left as they stand" in w for w in res["warnings"])
    _build(tmp_path, _spec(_AB))
    assert dru.read_text() == edited


def test_an_isolation_rule_changed_by_hand_is_not_called_verified(tmp_path):
    spec = FAMILIES["isolation"][0]
    _build(tmp_path, spec)
    dru = _dru(tmp_path)
    old = next(ln for ln in dru.read_text().splitlines() if "(constraint clearance" in ln)
    edited = dru.read_text().replace(old, "\t(constraint clearance (min 0.2mm)))")
    dru.write_text(edited)
    with pytest.raises(ValueError, match=r"iso_clearance_MAINS_SELV.*not the derived one"):
        _build(tmp_path, spec)
    assert dru.read_text() == edited


def test_a_net_the_sheet_renames_does_not_strand_its_rule(tmp_path):
    """With a sheet, the board takes its net names (A becomes /A) and the rule follows
    after it was written; the next build must still know the rule."""
    _build(tmp_path, _keepout(), schematic=True)
    text = _dru(tmp_path).read_text()
    assert "A.NetName != 'A'" not in text and "A.NetName != " in text
    _build(tmp_path, _keepout(), schematic=True)
    assert _dru(tmp_path).read_text() == text
    _build(tmp_path, _spec(_AB), schematic=True)
    assert not _dru(tmp_path).exists()


def test_the_design_records_follow_the_file(tmp_path):
    from silkrein.analysis import design_records

    from kicad_mcp.tools import authoring

    project = design_records.Project(tmp_path, "p")
    for spec, there in ((_keepout(), True), (_spec(_AB), False), (_spec(_AB), False),
                        (_keepout(), True)):
        authoring.build_project(copy.deepcopy(spec), str(tmp_path), "p", schematic=False)
        report = design_records.check(project)
        assert report["ok"], (report["drift"], report["stale"], report["problems"])
        assert ("custom_rules" in design_records.read_index(project)[0]) is there

    authoring.build_project(_spec(_AB), str(tmp_path), "p", schematic=False)
    _dru(tmp_path).write_text(HEADER + _MINE)            # one made by hand is noticed
    (row,) = design_records.check(project)["drift"]
    assert (row["record"], row["state"]) == ("custom_rules", "not_indexed")


# --- a directory from before the record had the rules ---------------------------------

def _forget(out: Path, *, keep_hash: bool = True) -> None:
    side = out / "p.kicad_mcp.board.json"
    record = json.loads(side.read_text())
    del record["dru_rules"]
    if not keep_hash:
        del record["files"]["p.kicad_dru"]
    side.write_text(json.dumps(record))


def test_an_older_builds_untouched_file_is_the_builds(tmp_path):
    _build(tmp_path, _keepout())
    _forget(tmp_path)
    res = _build(tmp_path, _spec(_AB))
    assert not _dru(tmp_path).exists() and not _dru_warnings(res)


def test_an_older_rule_nothing_proves_stays_and_is_named(tmp_path):
    _build(tmp_path, _keepout())
    _forget(tmp_path, keep_hash=False)
    text = _dru(tmp_path).read_text()
    res = _build(tmp_path, _spec(_AB))
    assert _dru(tmp_path).read_text() == text
    assert any("cannot prove" in w and "ko_ANT" in w for w in res["warnings"])


def test_an_older_file_with_a_users_rule_loses_nothing(tmp_path):
    _build(tmp_path, _keepout())
    dru = _dru(tmp_path)
    dru.write_text(dru.read_text() + _MINE)
    _build(tmp_path, _keepout())                         # hashed with the user's rule in it
    _forget(tmp_path)
    text = dru.read_text()
    _build(tmp_path, _spec(_AB))
    assert dru.read_text() == text


# --- the writer alone ------------------------------------------------------------------

_A = '(rule "ko_A"\n\t(condition "A.insideArea(\'A\')")\n\t(constraint disallow track))'
_B = _A.replace("A'", "B'").replace("ko_A", "ko_B")


def _writer(tmp_path: Path, text: str | bytes, *recorded: str) -> Path:
    raw = text.encode() if isinstance(text, str) else text
    (tmp_path / "p.kicad_dru").write_bytes(raw)
    (tmp_path / "p.kicad_mcp.board.json").write_text(
        json.dumps({"files": {}, "dru_rules": list(recorded)}))
    return tmp_path / "p.kicad_pcb"


def test_line_endings_and_other_bytes_survive(tmp_path):
    mine = b"# caf\xe9\r\n" + _MINE.replace("\n", "\r\n").encode()
    ours = (_A + "\n").replace("\n", "\r\n").encode()
    pcb = _writer(tmp_path, b"(version 1)\r\n" + ours + mine, _A)
    assert write_build_rules(pcb, []) == _dru(tmp_path)
    assert _dru(tmp_path).read_bytes() == b"(version 1)\r\n" + mine


def test_ours_goes_back_where_it_stood(tmp_path):
    later = _MINE.replace("mine", "later")
    pcb = _writer(tmp_path, HEADER + _MINE + _A + "\n" + later, _A)
    write_build_rules(pcb, [_B])
    assert _dru(tmp_path).read_text() == HEADER + _MINE + _B + "\n" + later


@pytest.mark.parametrize("theirs", [
    "# " + _A.replace("\n", "\n# ") + "\n", _A.replace("track", "via") + "\n",
    "# a note\n", '(rule bus_ctrl (constraint skew (max 1mm)))\n'])
def test_what_is_not_word_for_word_ours_stays(tmp_path, theirs):
    pcb = _writer(tmp_path, HEADER + theirs, _A)
    result: dict = {}
    assert write_build_rules(pcb, [], result) is None
    assert _dru(tmp_path).read_text() == HEADER + theirs and not result


def test_an_empty_file_the_build_never_wrote_stays(tmp_path):
    pcb = _writer(tmp_path, HEADER)
    assert write_build_rules(pcb, []) is None
    assert _dru(tmp_path).read_text() == HEADER


def test_the_peg_rule_of_a_part_that_left_goes(tmp_path):
    pcb, dru = tmp_path / "p.kicad_pcb", _dru(tmp_path)
    pcb.write_text('(kicad_pcb\n(footprint "x:y"\n\t(property "Reference" "J1" (at 0 0 0))\n'
                   '\t(pad "" np_thru_hole circle (at 0 0))\n\t(pad "1" smd rect (at 1 0))\n)\n)\n')
    here, gone = own_npth_dru_rules(["J1", "J'9"])
    wider = own_npth_dru_rules(["J8"])[0].replace("0.15mm", "0.1mm")       # the user's
    dru.write_text("\n".join([HEADER.strip(), gone, here, wider]) + "\n")
    assert merge_own_npth_rules(pcb)["action"] == "kept_existing"
    assert dru.read_text() == "\n".join([HEADER.strip(), here, wider]) + "\n"
