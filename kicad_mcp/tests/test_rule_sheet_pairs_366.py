"""#366: the board of a rule-drawn sheet still has its differential pairs, by name.

A net that is drawn as wire alone gets KiCad's own name on the board, and a pair is found by its
two names. So a pair, and every net the ``board`` block names, carries its name on the sheet.
"""
from __future__ import annotations

import json
import re
import subprocess

import pytest
from silkrein.core.analysis.length_match import find_diff_pairs
from silkrein.parts.authoring.stock_symbols import stock_index
from silkrein.schematic.authoring.rule_layout import draw, layout
from silkrein.schematic.authoring.rule_layout.board_names import board_nets
from silkrein.schematic.authoring.rule_layout.model import Model
from silkrein.schematic.authoring.rule_layout.reading import Reading

from tests._circuits_366 import circuit, written
from tests.test_sheet_layout_366 import _build, _switch

pytestmark = pytest.mark.skipif("Device:R" not in stock_index(),
                                reason="KiCad's symbol libraries are not installed")

PARTS = """
J1 | USB | x4
J2 | HOST | x4
R1 | 22
R2 | 22
"""
NETS = """
VBUS: J1.1 J2.1
GND: J1.4 J2.4
USB_D_P: J1.3 R1.1
USB_D_N: J1.2 R2.1
MCU_D_P: R1.2 J2.3
MCU_D_N: R2.2 J2.2
"""


def _usb() -> dict:
    spec = written(PARTS, NETS)
    for part in spec["parts"]:
        part.pop("sheet")
    spec["board"] = {"layers": 4, "fab_profile": "jlcpcb_4layer", "controlled_impedance": True,
                     "impedance_targets": [{"pair": ["USB_D_P", "USB_D_N"], "zdiff": 90},
                                           {"pair": ["MCU_D_P", "MCU_D_N"], "zdiff": 90}]}
    return spec


@pytest.fixture(scope="module")
def usb(tmp_path_factory):
    out = tmp_path_factory.mktemp("usb")
    return _build(_usb(), out), out


def test_a_board_block_that_names_a_net_redraws_a_rule_drawn_sheet(tmp_path):
    """The general reuse key leaves the ``board`` block out, and the rule layout reads the names
    in it: such a sheet was kept without the label. (The name is on the wire before too, as the
    author's; the board's own label is put there first and does not depend on the room.)"""
    spec = _switch()
    _build(spec, tmp_path)
    assert "GATE" in draw(spec).drawing.named
    spec["board"] = {"layers": 2}                                   # names no net
    assert _build(spec, tmp_path)["schematic_reuse"]["how"] == "kept"
    spec["board"] = {"impedance_targets": [{"net": "GATE", "z0": 50}]}
    r = _build(spec, tmp_path)
    assert (r["sheet_layout"]["drawn_by"], r["schematic_reuse"]["how"]) == ("rule", "drawn")
    assert '(label "GATE"' in (tmp_path / "p.kicad_sch").read_text()
    assert "GATE" not in draw(spec).drawing.named
    assert _build(spec, tmp_path)["schematic_reuse"]["how"] == "kept"


def test_the_pairs_are_found_on_the_default_board(usb):
    r, out = usb
    assert r["sheet_layout"]["drawn_by"] == "rule", r["sheet_layout"]
    names = set(re.findall(r'\(net \d+ "([^"]+)"\)', (out / "p.kicad_pcb").read_text()))
    assert sorted(find_diff_pairs(sorted(names))) == [
        ("/MCU_D_P", "/MCU_D_N"), ("/USB_D_P", "/USB_D_N")]
    assert r["netlist_partition"]["ok"]


def test_kicad_sees_the_pair_too(usb, tmp_path):
    """One track on a leg, and a rule that speaks of pairs only."""
    _r, out = usb
    for f in out.glob("p.kicad_*"):
        (tmp_path / f.name).write_bytes(f.read_bytes())
    board = tmp_path / "p.kicad_pcb"
    text = board.read_text()
    number = re.search(r'\(net (\d+) "/USB_D_P"\)', text)[1]
    track = (f'\t(segment (start 200 200) (end 230 200) (width 0.2) (layer "F.Cu") (net {number})'
             ' (uuid "00000000-0000-4000-8000-000000000001"))\n')
    end = text.rstrip().rindex(")")
    board.write_text(text[:end] + track + ")\n")
    (tmp_path / "p.kicad_dru").write_text(
        '(version 1)\n(rule "pair" (condition "A.inDiffPair(\'*\')")'
        " (constraint track_width (min 5mm)))\n")
    report = tmp_path / "drc.json"
    subprocess.run(["kicad-cli", "pcb", "drc", "--format", "json", "-o", str(report), str(board)],
                   check=False, capture_output=True)
    said = json.loads(report.read_text())["violations"]
    assert [v["type"] for v in said if "rule 'pair'" in v["description"]] == ["track_width"]


def test_the_names_are_no_miss_of_the_tag_rule_and_a_plain_net_gets_none():
    spec = _usb()
    spec["nets"][2]["name"], spec["nets"][3]["name"] = "LINE_A", "LINE_B"
    spec["board"] = {"impedance_targets": [{"net": "MCU_D_P", "z0": 50}]}
    result = draw(spec)
    assert result.report.missed == ()
    named = {n for n, *_ in result.drawing.labels}
    assert {"MCU_D_P", "MCU_D_N"} <= named


def test_the_inputs_of_an_amplifier_are_no_pair():
    spec = written("""
U1 | LM321 | Amplifier_Operational:LM321 | Package_TO_SOT_SMD:SOT-23-5
R1 | 1k
R2 | 10k
R3 | 1k
R4 | 10k
J1 | IN | x3
J2 | OUT | x2
C1 | 100nF
""", """
+5V: U1.5 C1.1 J1.3
GND: U1.2 C1.2 R4.2 J2.2
A: J1.1 R1.1
B: J1.2 R3.1
INN: R1.2 R2.1 U1.3
INP: R3.2 R4.1 U1.1
VO: R2.2 U1.4 J2.1
""")
    assert not {"INN", "INP"} & board_nets(Model(spec, Reading(spec)))
    d = draw(spec).drawing  # their names are the author's words on a wire, not a pair for the board
    assert {"INN", "INP"} & {n for n, *_ in d.labels} <= d.named


@pytest.mark.parametrize("room", [True, False])
def test_a_net_drawn_as_a_wire_is_probed_by_its_name(tmp_path, monkeypatch, room):
    """The deck once knew the middle of a filter as ``Net-_C1-Pad1_`` alone. That is still so
    where the wire has no room for its name; with the name on it KiCad says ``/MID``."""
    from silkrein.analysis.simulation import _normalize_probe, materialize_netlist
    if not room:
        monkeypatch.setattr(layout, "name_author_nets", lambda _d, _m: None)
    r = _build(written("R1 | 1k\nC1 | 100n\nR2 | 1k\nC2 | 100n",
                       "IN: R1.1\nMID: R1.2 C1.1 R2.1\nOUT: R2.2 C2.1\nGND: C1.2 C2.2"), tmp_path)
    assert r["sheet_layout"]["drawn_by"] == "rule"
    deck, _report = materialize_netlist(r["files"]["sch"], tmp_path / "work")
    lines = {ln.split()[0]: set(ln.split()[1:3]) for ln in deck.splitlines() if ln[:1] in "RC"}
    mid = "/MID" if room else "MID"
    assert mid in lines["R2"]
    assert lines["C1"] == {mid, "GND"}
    assert {_normalize_probe(n, set().union(*lines.values())) for n in ("MID", "OUT")} == {
        "MID", "OUT"}


@pytest.mark.parametrize("name", ["lowside_relay", "two_grounds", "opamp_noninv_filter"])
def test_a_reader_of_the_sheet_gets_the_nets_of_the_spec(tmp_path, name):
    """``extract_spec`` follows wire ends: it once saw a wire that joins another in its middle as
    a net of its own, and called every wire without a label by a pin."""
    from silkrein.schematic.authoring.sch_extractor import extract_spec
    spec = circuit(name)
    r = _build(spec, tmp_path)
    assert r["sheet_layout"]["drawn_by"] == "rule"
    read = extract_spec(r["files"]["sch"])
    assert {n["name"]: sorted(n["nodes"]) for n in read["nets"]} == {
        n["name"]: sorted([str(a), str(b)] for a, b in n["nodes"]) for n in spec["nets"]}
