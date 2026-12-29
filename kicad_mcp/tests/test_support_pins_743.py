"""#743: why a pin is passive, whether BOOT / COMP / SS are wired as such pins must be, and
the note the sheet gets when one is not."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from silkrein.analysis.analysis import NetGraph, check_support_pins
from silkrein.authoring.authoring import project_builder as pb
from silkrein.core.authoring.sch import support_pins as sp
from silkrein.core.cli import find_kicad_cli
from silkrein.core.schematic import describe_project
from silkrein.schematic.authoring.sch import sheet_reuse
from silkrein.schematic.authoring.sch.obstacle_pool import Kind
from silkrein.schematic.authoring.sch.obstacle_pool_parser_build import build_pool_from_sch
from silkrein.schematic.authoring.sch.support_pin_notes import write_support_pin_notes
from silkrein.schematic.authoring.sch_extractor import extract_spec
from silkrein.server.verify_summary import bring_up

pytest.importorskip("pypdf")

from tests import _buck_743 as buck
from tests._live_parts import PACKAGES, load_truth

# --- what a pin name says ---------------------------------------------------------------


def _roles(*names):
    return list(sp.roles_by_name({str(i): n for i, n in enumerate(names)}).values())


@pytest.mark.parametrize(("names", "roles"), [
    (("BOOT", "PH", "GND"), ["bootstrap"]),
    (("VBST", "SW", "VFB"), ["bootstrap"]),
    (("COMP", "SS", "FB", "VIN"), ["compensation", "soft_start"]),
    (("SS/TR", "SW", "FB"), []),                    # may follow another supply
    (("COMP/EN", "SW", "FB"), []),
    (("BOOT", "PA0", "NRST"), []),                  # an MCU's boot strap
    (("PB2/BOOT1", "SW1", "FB"), []),
    (("SS", "SCK", "MOSI", "FB"), []),              # a chip select
    (("COMP", "IN+", "IN-"), []),                   # a comparator's output
])
def test_a_name_counts_only_where_it_can_mean_that(names, roles):
    assert _roles(*names) == roles


def test_the_answer_key_follows_the_rule_and_keeps_the_datasheets_label():
    changed = {}
    for part in sorted(PACKAGES):
        pins = {str(p["number"]): p for p in load_truth(part)["pins"]}
        for pad in sp.roles_by_name({k: p["name"] for k, p in pins.items()}):
            assert pins[pad]["type"] == "passive", (part, pad)
            changed.setdefault(part, []).append(pins[pad]["datasheet_type"])
    assert sum(map(len, changed.values())) == 17
    assert set(changed) == {"LMR33630ADDAR", "TAS5731MPHPR", "TPS54331DDAR", "TPS54331DR",
                            "TPS546D24ARVFR", "TPS563201DDCR", "TPS61088RHLR"}
    (ss,) = [p for p in load_truth("TPS62130RGTR")["pins"] if p["name"] == "SS/TR"]
    assert ss["type"] == "input"


def test_a_generated_symbol_says_why_its_pins_are_passive(tmp_path):
    assert f'"{sp.FIELD}" "1=bootstrap;4=soft_start;6=compensation"' in buck.symbol_block(tmp_path)
    assert ";5=unknown;" in buck.symbol_block(tmp_path, unplaced="VSENSE")
    assert sp.read_roles("1=bootstrap; 5=unknown;7=nonsense;x") == {
        "1": "bootstrap", "5": "unknown"}


# --- the wiring ----------------------------------------------------------------------------

_IC = {"1": ("BOOT", "passive"), "2": ("PH", "power_out"), "3": ("SS", "passive"),
       "4": ("COMP", "passive"), "5": ("GND", "power_in"), "6": ("VSENSE", "input")}
_GOOD = {"BOOT": ["U1.1", "C1.1"], "SW": ["U1.2", "C1.2", "L1.1"], "SS": ["U1.3", "C2.1"],
         "COMP": ["U1.4", "R1.1"], "RC": ["R1.2", "C3.1"],
         "GND": ["U1.5", "C2.2", "C3.2"], "FB": ["U1.6", "R2.1"], "VOUT": ["R2.2", "L1.2"]}
_LIB = {"C": "Device:C", "R": "Device:R", "L": "Device:L"}


def _check(recorded=None, *, open_flagged=False, others=None, **nets):
    """The findings for :data:`_GOOD` with some of its nets replaced."""
    types = {"U1": _IC, **(others or {})}
    described = []
    for name, nodes in {**_GOOD, **nets}.items():
        rows = []
        for node in nodes:
            ref, pin = node.split(".")
            pf, kind = types.get(ref, {}).get(pin, ("", "passive"))
            flag = "+no_connect" if open_flagged and len(nodes) == 1 else ""
            rows.append({"ref": ref, "pin": pin, "pinfunction": pf, "pintype": kind + flag})
        described.append({"name": name, "code": name, "nodes": rows})
    refs = sorted({n["ref"] for d in described for n in d["nodes"]})
    graph = NetGraph.from_describe({"nets": described, "components": [
        {"ref": r, "lib_id": _LIB.get(r[0], "x:IC"), "value": "", "pin_roles": recorded
         if r == "U1" else None} for r in refs]})
    return check_support_pins(graph)


def _kinds(report):
    return [v["kind"] for v in report["violations"]]


def test_right_wiring_is_quiet():
    got = _check()
    assert (got["violations"], got["suppressed"]) == ([], [])
    assert [p["role"] for p in got["support_pins"]] == ["bootstrap", "soft_start", "compensation"]


_MCU = {"U2": {"1": ("OUT", "output"), "2": ("VDD", "power_in"), "3": ("GND", "power_in")}}


@pytest.mark.parametrize(("nets", "kinds"), [
    ({"BOOT": ["U1.1"], "SW": ["U1.2", "L1.1"]}, ["bootstrap_open"]),
    ({"SW": ["U1.2", "L1.1"], "GND": ["U1.5", "C1.2", "C2.2", "C3.2"]},
     ["bootstrap_no_capacitor"]),                                       # capacitor to ground
    ({"BOOT": ["U1.1", "R9.1"], "SW": ["U1.2", "R9.2", "L1.1"]},
     ["bootstrap_no_capacitor"]),                                       # a resistor only
    ({"BOOT": ["U1.1", "R9.1"], "MID": ["R9.2", "C1.1"]}, []),          # with a series resistor
    ({"COMP": ["U1.4"], "RC": ["R1.1", "R1.2", "C3.1"]}, ["compensation_open"]),
    ({"COMP": ["U1.4", "U2.1", "R1.1"]}, ["compensation_driven"]),
    ({"COMP": ["U1.4", "X1.1"]}, ["compensation_no_network"]),
    ({"SS": ["U1.3"]}, ["soft_start_open"]),
    ({"SS": ["U1.3", "R8.1"]}, ["soft_start_no_capacitor"]),
    ({"SS": ["U1.3", "C2.1", "U2.1"]}, ["soft_start_driven"]),
    ({"SS": [], "GND": ["U1.5", "U1.3", "C3.2"]}, ["soft_start_on_ground"]),
])
def test_wrong_wiring_is_named(nets, kinds):
    assert _kinds(_check(others=_MCU, **nets)) == kinds


def test_what_may_be_meant_is_let_through_and_said():
    flagged = _check(open_flagged=True, SS=["U1.3"])
    assert not flagged["violations"]
    assert "not connected" in flagged["suppressed"][0]["suppressed_by"]
    internal = _check(COMP=[], VCC=["U1.4", "C8.1"])
    assert not internal["violations"]
    assert "internal" in internal["suppressed"][0]["suppressed_by"]


def test_paralleled_phases_share_their_comp_pin():
    second = {"U3": {"1": ("COMP", "output"), "2": ("SW", "power_out"), "3": ("FB", "input")}}
    assert _kinds(_check(others=second, COMP=["U1.4", "U3.1", "R1.1"], SW2=["U3.2", "L2.1"],
                         FB2=["U3.3", "R7.1"])) == []


def test_a_channel_wants_its_own_switch_node():
    amp = {"U1": {"1": ("BST_A", "passive"), "2": ("OUT_A", "power_out"),
                  "3": ("OUT_B", "power_out"), "4": ("NC", "passive"), "5": ("GND", "power_in"),
                  "6": ("X", "input")}}
    right = {"BOOT": ["U1.1", "C1.1"], "SW": ["U1.2", "C1.2"], "SS": ["U1.3", "C2.1"]}
    assert _kinds(_check(others=amp, **right)) == []
    crossed = {"BOOT": ["U1.1", "C1.1"], "SW": ["U1.2", "L1.1"], "SS": ["U1.3", "C1.2"]}
    got = _check(others=amp, **crossed)
    assert _kinds(got) == ["bootstrap_no_capacitor"]
    assert got["violations"][0]["reason"] == "no capacitor to OUT_A"


def test_a_pin_of_unknown_purpose_is_always_named():
    assert _kinds(_check(recorded={"6": "unknown"})) == ["unknown_purpose"]


# --- the sheet -------------------------------------------------------------------------------

def _build(tmp_path, *, right):
    return pb.build_project(
        buck.buck(right=right), tmp_path / "out", project_name="buck",
        extra_lib_symbols={buck.LIB_ID: buck.symbol_block(tmp_path)})


def _erc(sch):
    out = sch.with_suffix(".erc.json")
    subprocess.run([str(find_kicad_cli()), "sch", "erc", "--format", "json", "--severity-all",
                    "-o", str(out), str(sch)], check=False, capture_output=True, timeout=60)
    return [v["description"] for s in json.loads(out.read_text())["sheets"]
            for v in s["violations"] if v["type"] == "generic-warning"]


@pytest.fixture(scope="module")
def wrong(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("wrong")
    return tmp, _build(tmp, right=False), tmp / "out" / "buck.kicad_sch"


NOTES = ["CHECK U1 pin 1 (BOOT): not connected", "CHECK U1 pin 4 (SS): not connected"]


def test_a_wrong_build_says_it_in_the_result_and_on_the_sheet(wrong):
    _, result, sch = wrong
    assert [v["kind"] for v in result["support_pins"]["violations"]] == [
        "bootstrap_open", "soft_start_open"]
    assert result["support_pins"]["noted_on_sheet"] == ["U1.1", "U1.4"]
    assert [w.split(". ")[0] for w in result["warnings"] if w.startswith("CHECK")] == NOTES
    pool = build_pool_from_sch(sch)
    notes = [o for o in pool.iter_kind(Kind.FREE_TEXT) if o.name.startswith("CHECK")]
    assert sorted(o.name for o in notes) == NOTES
    for note in notes:
        for o in pool.iter_obstacles():
            if o.uuid != note.uuid and o.kind is not Kind.SUBSYSTEM_REGION:
                assert (note.bbox[2] <= o.bbox[0] or note.bbox[0] >= o.bbox[2]
                        or note.bbox[3] <= o.bbox[1] or note.bbox[1] >= o.bbox[3]), (note, o)


def test_kicads_erc_reports_the_notes(wrong):
    try:
        find_kicad_cli()
    except FileNotFoundError:
        pytest.skip("kicad-cli not installed")
    _, _, sch = wrong
    assert sorted(_erc(sch)) == NOTES
    described = describe_project(sch)
    (roles,) = [c["pin_roles"] for c in described["components"] if "pin_roles" in c]
    assert roles == {"1": "bootstrap", "4": "soft_start", "6": "compensation"}
    seen = bring_up(sch, lambda _p: described)["checks"]["support_pins"]
    assert (seen["status"], seen["findings"]) == ("findings", 1)
    assert seen["worst"][0]["name"] == "BOOT"


def test_the_notes_are_not_the_users_annotations(wrong):
    assert "annotations" not in extract_spec(wrong[2])


def test_notes_come_go_and_never_double(wrong, tmp_path):
    noted = wrong[2].read_text()
    sch = tmp_path / "s.kicad_sch"
    findings = wrong[1]["support_pins"]["violations"]
    sch.write_text(noted)
    assert len(write_support_pin_notes([sch], findings)) == 2
    assert sch.read_text() == noted
    write_support_pin_notes([sch], [])
    clean = sch.read_text()
    assert "CHECK" not in clean
    assert "ERC_WARNING" not in clean
    mine = ('\t(text "${ERC_WARNING mine}"\n\t\t(at 20.0 20.0 0)\n\t\t(effects (font (size 1 1)))\n'
            '\t\t(uuid "7f3cbb0e-3b6e-4c41-9d5e-0f3f1b1c2d3e")\n\t)\n')
    sch.write_text(clean.replace("\t(sheet_instances", mine + "\t(sheet_instances"))
    write_support_pin_notes([sch], [])
    assert "ERC_WARNING mine" in sch.read_text()


def test_the_reuse_record_follows_the_note(wrong, tmp_path):
    sch = tmp_path / "s.kicad_sch"
    sch.write_text(wrong[2].read_text())
    write_support_pin_notes([sch], [])
    record = sheet_reuse.record_path(sch)
    for known, follows in ((sheet_reuse.sheet_sha(sch), True), ("someone else's file", False)):
        write_support_pin_notes([sch], [])
        record.write_text(json.dumps({"schema": sheet_reuse.SCHEMA, "runs": {},
                                      "file": {"key": "k", "sha256": known, "result": {}}}))
        write_support_pin_notes([sch], wrong[1]["support_pins"]["violations"])
        now = json.loads(record.read_text())["file"]["sha256"]
        assert (now == sheet_reuse.sheet_sha(sch)) is follows


def test_a_right_build_gets_no_note_and_its_sheet_is_left_alone(tmp_path, monkeypatch):
    seen = []
    real = pb.note_support_pins

    def spy(opts, sheets, *args, **kwargs):
        before = [Path(p).read_bytes() for p in sheets]
        report = real(opts, sheets, *args, **kwargs)
        seen.append((before, [Path(p).read_bytes() for p in sheets]))
        return report
    monkeypatch.setattr(pb, "note_support_pins", spy)
    result = _build(tmp_path, right=True)
    assert "support_pins" not in result
    ((before, after),) = seen
    assert before
    assert before == after


def test_a_rebuild_keeps_the_noted_sheet(wrong):
    tmp, _, sch = wrong
    drawn = sch.read_bytes()
    for _ in range(2):          # the first one still settles the record, notes or none
        again = _build(tmp, right=False)
        assert sch.read_bytes() == drawn
        assert not again.get("drawn_edits")
        assert again["support_pins"]["noted_on_sheet"] == ["U1.1", "U1.4"]
    assert again["schematic_reuse"]["how"] == "kept"
