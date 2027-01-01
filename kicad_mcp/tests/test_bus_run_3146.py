"""SR-3146 — a parallel run between two facing pin rows ships as a KiCad bus.

Three things are pinned here:

* the emitter (``sch_gd.bus_run``): which runs qualify, what is drawn, and that
  the master switch reproduces the old sheet;
* KiCad's own reading of the drawing (kicad-cli 10 is the oracle): every member
  net connects pin to pin under the BARE spec name, and ERC — which checks bus
  membership with ``net_not_bus_member`` — is silent, for a vector bus and for
  a group behind a ``(bus_alias …)``;
* the scorer, in both directions: a clean bus draws no dangling-wire, crossing
  or struck-label finding, and a wire drawn across the bus, a wire across the
  member stubs, an entry on no bus and a member label left on its wire's line
  are each still reported.
"""
from __future__ import annotations

import inspect
import json
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET

import pytest
from silkrein.schematic.authoring.sch_gd import bus_run
from silkrein.schematic.authoring.sch_gd.verification.corpus_render import diagnose

from kicad_mcp.authoring.sch.boundary_score import score_schematic
from kicad_mcp.authoring.sch.emit import emit_label, emit_wire_segment
from kicad_mcp.authoring.sch_gd.glue import run_on_spec
from kicad_mcp.authoring.sch_gd.verification import golden

_VECTOR = [f"D{i}" for i in range(8)]
_GROUP = ["SDA", "SCL", "MOSI", "MISO", "SCK", "CS_N", "IRQ", "RST"]
needs_kicad = pytest.mark.skipif(shutil.which("kicad-cli") is None,
                                 reason="needs kicad-cli (the oracle)")


def _spec(names, gap=15.24, skip=()):
    """A 74HC245's B side wired straight across to an 8-pin header, as an agent
    poses it: ``place`` the header beside the IC, one ``draw`` chain per net.
    Rows in ``skip`` are left unconnected on both parts."""
    parts = [
        {"ref": "U1", "value": "74HC245", "symbol": "74xx:74HC245",
         "footprint": "Package_SO:SOIC-20W_7.5x12.8mm_P1.27mm"},
        {"ref": "J1", "value": "HDR", "symbol": "Connector_Generic:Conn_01x08",
         "footprint": "Connector_PinHeader_2.54mm:PinHeader_1x08_P2.54mm_Vertical",
         "role": "connector"},
    ]
    nets = [{"name": nm, "nodes": [["U1", str(18 - i)], ["J1", str(i + 1)]]}
            for i, nm in enumerate(names) if i not in skip]
    nets += [{"name": "+3V3", "nodes": [["U1", "20"]]},
             {"name": "GND", "nodes": [["U1", "10"], ["U1", "19"], ["U1", "1"]]}]
    draw = [{"place": "J1", "relative_to": "U1", "side": "right", "gap_mm": gap,
             "align": "pin:U1.18=J1.1", "override": True}]
    draw += [{"anchor": f"U1.{18 - i}", "override": True, "chain": [{"to": f"J1.{i + 1}"}]}
             for i in range(len(names)) if i not in skip]
    return {"parts": parts, "nets": nets, "draw": draw}


def _sheet(tmp_path_factory, names, tag, **kw):
    res = run_on_spec(_spec(names, **kw))
    path = tmp_path_factory.mktemp(tag) / "sheet.kicad_sch"
    path.write_text(golden._serialize(res))
    return res, path


@pytest.fixture(scope="module")
def vector(tmp_path_factory):
    return _sheet(tmp_path_factory, _VECTOR, "vec")


@pytest.fixture(scope="module")
def group(tmp_path_factory):
    return _sheet(tmp_path_factory, _GROUP, "grp")


def _kinds(path, **kw) -> dict:
    sc = score_schematic(path, **kw)
    out: dict[str, int] = {}
    for v in (*sc.lethal, *sc.hard, *sc.soft):
        out[v.kind.value] = out.get(v.kind.value, 0) + 1
    return out


def _eyeball(path) -> dict:
    from silkrein.schematic.schematic_inspect import EYEBALL_SCORE_KWARGS
    return _kinds(path, **EYEBALL_SCORE_KWARGS)


def _with(path, tmp_path, *blocks, drop=None):
    """``path``'s sheet with ``blocks`` added (and ``drop`` regex removed)."""
    text = path.read_text()
    if drop:
        text, n = re.subn(drop, "", text)
        assert n, drop
    head, _sep, _tail = text.rpartition("\t(sheet_instances")
    assert head, "no sheet_instances block to insert before"
    out = tmp_path / "edited.kicad_sch"
    out.write_text(head + "".join(b + "\n" for b in blocks) + "\t(sheet_instances" + _tail)
    return out


def _bus_x_and_rows(text):
    bus = re.search(r"\t\(bus\n\t\t\(pts \(xy ([\d.]+) ([\d.]+)\) \(xy ([\d.]+) ([\d.]+)\)\)", text)
    x, y0, y1 = float(bus.group(1)), float(bus.group(2)), float(bus.group(4))
    return x, min(y0, y1), max(y0, y1)


# ---------------------------------------------------------------- the emitter

def test_vector_run_is_drawn_as_one_bus(vector):
    res, path = vector
    assert [(b.label, b.nets) for b in res.geometry.buses] == [("D[0..7]", tuple(_VECTOR))]
    text = path.read_text()
    assert len(re.findall(r"\t\(bus\n", text)) == 1
    assert len(re.findall(r"\t\(bus_entry\n", text)) == 16
    assert text.count('(global_label "D[0..7]"') == 1
    # two stubs and two plain, raised member labels per net; no pin-to-pin wire
    for name in _VECTOR:
        assert len(re.findall(rf'\t\(label "{name}"\n.*\n.*\(justify (?:left|right) bottom\)',
                              text)) == 2, name
        assert f'(global_label "{name}"' not in text
    assert sum(1 for w in res.geometry.wires if w.net in _VECTOR) == 16


def test_irregular_names_ship_as_a_group_behind_an_alias(group):
    res, path = group
    assert [b.label for b in res.geometry.buses] == ["{U1_J1}"]
    text = path.read_text()
    assert '(bus_alias "U1_J1"' in text
    assert '(members "SDA" "SCL" "MOSI" "MISO" "SCK" "CS_N" "IRQ" "RST")' in text


def test_master_switch_restores_the_wires(monkeypatch, vector):
    monkeypatch.setattr(bus_run, "DRAW_BUS_RUNS", False)
    res = run_on_spec(_spec(_VECTOR))
    assert res.geometry.buses == []
    assert sum(1 for w in res.geometry.wires if w.net in _VECTOR) == 8
    text = golden._serialize(res)
    assert "(bus" not in text and "bottom)" not in text


def test_a_row_wired_elsewhere_leaves_a_hole_in_one_bus(tmp_path):
    """daq_node (rounds 3-4) wires GPIO0-3 and GPIO6-15 across and takes GPIO4-5
    elsewhere. Two buses in one column would overprint: the pair of rows is ONE
    run, and the vector spans the hole."""
    res = run_on_spec(_spec(_VECTOR, skip=(4, 5)))
    assert [(b.label, b.nets) for b in res.geometry.buses] == [
        ("D[0..7]", ("D0", "D1", "D2", "D3", "D6", "D7"))]
    if shutil.which("kicad-cli"):
        path = tmp_path / "hole.kicad_sch"
        path.write_text(golden._serialize(res))
        nets = _netlist(path, tmp_path)
        for i in (0, 1, 2, 3, 6, 7):
            assert nets.get(f"D{i}") == sorted([("J1", str(i + 1)), ("U1", str(18 - i))])
        assert "net_not_bus_member" not in _erc(path, tmp_path)
        assert not _BUS_NOISE & set(_eyeball(path))


def test_rows_with_no_adjacent_pair_stay_wires():
    res = run_on_spec(_spec(_VECTOR, skip=(1, 3, 5, 7)))
    assert res.geometry.buses == []


def test_a_short_run_stays_wires():
    res = run_on_spec(_spec(_VECTOR[:bus_run.MIN_NETS - 1]))
    assert res.geometry.buses == []


def test_a_wide_gap_stays_wires():
    res = run_on_spec(_spec(_VECTOR, gap=bus_run.MAX_GAP_MM + 5.08))
    assert res.geometry.buses == []


def test_labels_that_do_not_fit_stay_wires():
    long = [f"A_VERY_LONG_SIGNAL_NAME{i}" for i in range(8)]
    res = run_on_spec(_spec(long))
    assert res.geometry.buses == []
    assert sum(1 for w in res.geometry.wires if w.net in long) == 8


@pytest.mark.parametrize("names, refs, want", [
    (["GPIO0", "GPIO1", "GPIO2", "GPIO3"], ("U1", "J3"), ("GPIO[0..3]", None)),
    (["GPIO11", "GPIO12", "GPIO13", "GPIO14"], ("U1", "J3"), ("GPIO[11..14]", None)),
    # a hole in the range is a tap not taken here: still one vector
    (["GPIO22", "GPIO23", "GPIO24", "GPIO26"], ("U1", "J4"), ("GPIO[22..26]", None)),
    (["GPIO1", "GPIO1", "GPIO2", "GPIO3"], ("U1", "J4"),
     ("{U1_J4}", ("U1_J4", ("GPIO1", "GPIO1", "GPIO2", "GPIO3")))),
    (["SDA", "SCL", "IRQ", "RST"], ("U1", "J1"),
     ("{U1_J1}", ("U1_J1", ("SDA", "SCL", "IRQ", "RST")))),
    # zero-padded names are a vector over the last digit: D0[0..3] expands to D00..D03
    (["D00", "D01", "D02", "D03"], ("U1", "J1"), ("D0[0..3]", None)),
    (["D08", "D09", "D10", "D11"], ("U1", "J1"),
     ("{U1_J1}", ("U1_J1", ("D08", "D09", "D10", "D11")))),
    (["A B", "C", "D", "E"], ("U1", "J1"), None),          # a space would split the member
    (["~{CS}", "C", "D", "E"], ("U1", "J1"), None),        # braces are bus syntax
])
def test_bus_label_for(names, refs, want):
    assert bus_run.bus_label_for(names, refs) == want


def test_no_lever_surface_was_added():
    """The pass is ship-only with a module switch, like the other ship passes:
    it must not appear as a ``_run_once`` knob (which would make it an override
    that skips auto-selection)."""
    from kicad_mcp.authoring.sch_gd.glue import _run_once
    assert not [p for p in inspect.signature(_run_once).parameters if "bus_run" in p]


# ------------------------------------------------------------ KiCad's reading

def _netlist(path, tmp_path) -> dict:
    out = tmp_path / "net.xml"
    subprocess.run(["kicad-cli", "sch", "export", "netlist", "--format", "kicadxml",
                    "-o", str(out), str(path)], check=True, capture_output=True)
    return {n.get("name"): sorted((x.get("ref"), x.get("pin")) for x in n.iter("node"))
            for n in ET.parse(out).getroot().iter("net")}


def _erc(path, tmp_path) -> dict:
    out = tmp_path / "erc.json"
    subprocess.run(["kicad-cli", "sch", "erc", "--format", "json", "--severity-all",
                    "-o", str(out), str(path)], capture_output=True, check=False)
    kinds: dict[str, int] = {}
    for sheet in json.loads(out.read_text()).get("sheets", []):
        for v in sheet.get("violations", []):
            kinds[v["type"]] = kinds.get(v["type"], 0) + 1
    return kinds


@needs_kicad
@pytest.mark.parametrize("which, names", [("vector", _VECTOR), ("group", _GROUP)])
def test_kicad_connects_every_member_under_its_bare_name(which, names, request, tmp_path):
    _res, path = request.getfixturevalue(which)
    nets = _netlist(path, tmp_path)
    for i, name in enumerate(names):
        # bare: a local label alone would name the net "/D0" (SR-1797)
        assert nets.get(name) == sorted([("J1", str(i + 1)), ("U1", str(18 - i))]), name
    erc = _erc(path, tmp_path)
    assert not {"net_not_bus_member", "bus_entry_needed", "unconnected_wire_endpoint",
                "label_dangling", "bus_to_net_conflict", "bus_to_bus_conflict"} & set(erc), erc


@needs_kicad
def test_kicad_erc_checks_bus_membership(vector, tmp_path):
    """The control for the test above: ERC is not silent about buses in general.
    A member stub relabelled with a name the bus does not carry is reported."""
    _res, path = vector
    text = path.read_text()
    edited = tmp_path / "stray.kicad_sch"
    edited.write_text(text.replace('(label "D3"', '(label "STRAY"'))
    assert _erc(edited, tmp_path).get("net_not_bus_member", 0) >= 1


# ----------------------------------------------------------------- the scorer

_BUS_NOISE = {"unconnected_wire_endpoint", "label_struck_by_own_wire", "wire_across_bus",
              "label_over_bus",
              "inter_net_wire_crossing", "split_wire_crossing", "label_over_foreign_wire",
              "label_anchor_on_foreign_wire", "wire_across_label_flag",
              "label_crossed_by_foreign_wire", "inter_net_wire_overlap"}


@pytest.mark.parametrize("which", ["vector", "group"])
def test_a_clean_bus_reads_clean(which, request):
    _res, path = request.getfixturevalue(which)
    assert not _BUS_NOISE & set(_kinds(path)), _kinds(path)
    assert not _BUS_NOISE & set(_eyeball(path)), _eyeball(path)
    d = diagnose(path, _spec(_VECTOR if which == "vector" else _GROUP))
    assert not _BUS_NOISE & {v["kind"] for v in d["violations"]}


@pytest.mark.parametrize("which", ["vector", "group"])
def test_a_clean_bus_has_no_report_only_finding(which, request):
    """#73: text or a glyph over the bus, and an entry with no wire. Planted sheets
    that do trip them: ``test_bus_ink_report_73.py``."""
    from silkrein.schematic.authoring.sch.composition_report import composition_report
    _res, path = request.getfixturevalue(which)
    rep = composition_report(path)
    kinds = ("text_or_glyph_over_bus", "bus_entry_without_wire")
    assert [rep["counts"][k] for k in kinds] == [0, 0], rep["findings"]
    assert rep["examined"]["bus_entry_without_wire"] == 16
    assert rep["examined"]["text_or_glyph_over_bus"] > 0


def test_a_wire_across_the_bus_line_is_reported(vector, tmp_path):
    _res, path = vector
    x, y0, _y1 = _bus_x_and_rows(path.read_text())
    # a short foreign wire through the bus line alone, between two entry landings
    y = y0 + 1.27
    edited = _with(path, tmp_path, emit_wire_segment((x - 0.6, y), (x + 0.6, y), "t-3146-a"))
    kinds = _kinds(edited, detect_unconnected_wire_endpoints=False)
    assert kinds.get("wire_across_bus") == 1, kinds
    # a longer one also cuts the two entries that flank the line there
    edited = _with(path, tmp_path, emit_wire_segment((x - 2.0, y), (x + 2.0, y), "t-3146-a2"))
    assert _kinds(edited, detect_unconnected_wire_endpoints=False).get("wire_across_bus") == 3


def test_a_label_across_the_bus_line_is_reported(vector, tmp_path):
    _res, path = vector
    x, y0, _y1 = _bus_x_and_rows(path.read_text())
    edited = _with(path, tmp_path, emit_label("FOREIGN", (x - 3.0, y0 + 0.6), "t-3146-c"))
    kinds = _kinds(edited)
    assert kinds.get("label_over_bus") == 1, kinds


def test_a_wire_across_the_member_stubs_is_still_a_crossing(vector, tmp_path):
    _res, path = vector
    text = path.read_text()
    x, _y0, _y1 = _bus_x_and_rows(text)
    stubs = re.findall(
        r"\t\(wire\n\t\t\(pts \(xy ([\d.]+) ([\d.]+)\) \(xy ([\d.]+) ([\d.]+)\)\)", text)
    rows = sorted({float(a[1]) for a in stubs if a[1] == a[3]
                   and max(float(a[0]), float(a[2])) < x - 1.0
                   and min(float(a[0]), float(a[2])) > x - 12.0})
    assert len(rows) >= 3
    xs = x - 3.0                                   # through the left stubs, off the labels' anchors
    base = _eyeball(path)
    edited = _with(path, tmp_path, emit_wire_segment(
        (xs, rows[0] - 1.0), (xs, rows[2] + 1.0), "t-3146-b"))
    kinds = _eyeball(edited)
    crossings = sum(kinds.get(k, 0) - base.get(k, 0)
                    for k in ("inter_net_wire_crossing", "split_wire_crossing"))
    assert crossings >= 3, (base, kinds)


def test_an_entry_on_no_bus_leaves_its_wire_dangling(vector, tmp_path):
    _res, path = vector
    edited = _with(path, tmp_path, drop=r"\t\(bus\n(?:\t\t.*\n)+?\t\)\n")
    assert _kinds(edited).get("unconnected_wire_endpoint") == 16


def test_a_member_label_on_its_wires_line_is_still_struck(vector, tmp_path):
    """The lift is what clears the member labels, not a blanket exemption: the
    same label without ``bottom`` is drawn along its stub and reported."""
    _res, path = vector
    edited = tmp_path / "flat.kicad_sch"
    edited.write_text(path.read_text().replace("(justify left bottom)", "(justify left)")
                      .replace("(justify right bottom)", "(justify right)"))
    assert _eyeball(edited).get("label_struck_by_own_wire") == 16


# ------------------------------------------------------------ the public build

@needs_kicad
def test_the_public_build_keeps_every_name_and_flags_no_member(tmp_path):
    """``build_project`` end to end: the board's pad nets and the schematic's net
    names agree (no ``renamed``), the partition is intact, and the one-global-label
    promotion — which runs on the written file, after the bus — adds no flag to a
    member: KiCad already names it bare through the global bus label."""
    from kicad_mcp.authoring.project_builder import build_project
    res = build_project(_spec(_VECTOR), str(tmp_path), project_name="busrun", place_board=True)
    assert res["ok"], res.get("error")
    part = res["netlist_partition"]
    assert part["checked"] and part["ok"] and part["names_checked"], part
    assert part["merged"] == [] and part["split"] == [] and part["renamed"] == [], part
    assert res["bus_runs"] == [{"label": "D[0..7]", "nets": _VECTOR}]
    report = res["one_global_label"]
    touched = {n for key in ("added", "promoted", "restubbed", "repromoted")
               for n in (report.get(key) or [])}
    assert not touched & set(_VECTOR), report
    assert not [a for a in report.get("across_wires", []) if a.get("net") in _VECTOR]
    text = (tmp_path / "busrun.kicad_sch").read_text()
    assert not [n for n in _VECTOR if f'(global_label "{n}"' in text]
    assert text.count('(global_label "D[0..7]"') == 1


def test_a_raised_label_promotes_to_a_flag_without_bottom():
    """``one_global_label`` reads a raised label as the plain label it is, and the
    flag it becomes does not carry ``bottom``: on a ``global_label`` KiCad lifts
    the TEXT inside the hex outline for it (measured on a render), which is not
    what a flag wants."""
    from kicad_mcp.authoring.sch.emit import emit_global_label
    from kicad_mcp.authoring.sch.one_global_label import _LABEL
    plain = emit_label("SDA", (100.33, 50.8), "u-1", justify="right", rotation_deg=180)
    raised = plain.replace("(justify right)", "(justify right bottom)")
    assert raised != plain
    for block in (plain, raised):
        m = _LABEL.search(block + "\n")
        assert m is not None and m.group(5) == "right", block
        flag = emit_global_label(m.group(1), (float(m.group(2)), float(m.group(3))), "u-2",
                                 rotation_deg=int(m.group(4)), justify=m.group(5))
        assert "bottom" not in flag
