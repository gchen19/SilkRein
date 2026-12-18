"""#154 — a sub-sheet draws ONE hierarchical label (the port) per cross-sheet net.

The run that found it: ``sensor_node`` (17 parts on power / mcu / sensor, SDA and SCL
``net_style: "hierarchical"``) shipped 6 ``hierarchical_label`` blocks for 2 nets on
the sensor sheet and 4 on the mcu sheet — the router labels a pin it does not wire,
and every label of a hierarchical net was drawn as a port.

``data/hier_154/sensor_six_ports.kicad_sch`` is that sensor sheet as ``main`` emitted
it (the pass's input), so the pass is tested on it without a build;
the spec itself (``fixtures/placement_162/sensor_node.spec.json``, already in the tree
for #162) is built end to end in the ``slow`` test.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from silkroute.schematic.authoring.sch import one_hier_port as ohp

_DATA = Path(__file__).parent / "data" / "hier_154"
_SIX = _DATA / "sensor_six_ports.kicad_sch"
_SPEC = Path(__file__).parent / "fixtures" / "placement_162" / "sensor_node.spec.json"
_needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None,
                                reason="kicad-cli not installed")
_KIND = re.compile(r'^\t\((label|global_label|hierarchical_label) "([^"]+)"', re.MULTILINE)


def _kinds(text: str) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for kind, name in _KIND.findall(text):
        out.setdefault(name, []).append(kind)
    return out


def _anchors(text: str) -> list[tuple]:
    """Every label's ``(name, x, y, rotation, justify, uuid)``, kind dropped."""
    return sorted(re.findall(
        r'^\t\((?:label|hierarchical_label) "([^"]+)"\n(?:\t\t\(shape \w+\)\n)?'
        r"\t\t\(at ([-\d.]+) ([-\d.]+) (-?\d+)\)\n"
        r"\t\t\(effects \(font \(size 1\.27 1\.27\)\) \(justify (\w+)\)\)\n"
        r'\t\t\(uuid "([^"]+)"\)', text, re.MULTILINE))


def _label(name: str, shape: str, x: float, y: float, uid: str) -> str:
    from kicad_mcp.authoring.sch.emit import emit_hierarchical_label
    return emit_hierarchical_label(name, (x, y), uid, shape=shape) + "\n"


def _sheet(*blocks: str) -> str:
    wire = ("\t(wire\n\t\t(pts (xy 10.0000 50.0000) (xy 110.0000 50.0000))\n"
            '\t\t(stroke (width 0) (type default))\n\t\t(uuid "w")\n\t)\n')
    return "(kicad_sch\n" + wire + "".join(blocks) + ")\n"


def test_the_fixture_is_the_defect():
    """The committed sheet is the one the issue describes: 3 ports each for SDA and SCL."""
    kinds = _kinds(_SIX.read_text())
    assert kinds == {"SCL": ["hierarchical_label"] * 3, "SDA": ["hierarchical_label"] * 3}


@pytest.mark.parametrize(("shape", "side", "port_x"), [
    ("input", "left", 20.0), ("output", "right", 100.0), ("bidirectional", "nearest", 100.0),
])
def test_the_port_is_the_label_nearest_the_edge_its_shape_reads_from(shape, side, port_x):
    """Drawing from x=10 to x=110: an input takes the leftmost label, an output the
    rightmost, anything else the label nearest either edge (100 is 10 from the right,
    20 is 10 from the left — the tie goes top-down, and 100 is drawn higher)."""
    text = _sheet(_label("N", shape, 20.0, 60.0, "a"), _label("N", shape, 60.0, 40.0, "b"),
                  _label("N", shape, 100.0, 30.0, "c"))
    blocks = ohp._ports(text)["N"]
    got_side, order = ohp._preference(blocks, ohp._x_extent(text))
    assert got_side == side
    assert float(blocks[order[0]].group(3)) == port_x


def test_a_demotion_keeps_the_anchor_and_changes_only_the_kind():
    text = _sheet(_label("N", "input", 20.0, 60.0, "a"), _label("N", "input", 60.0, 40.0, "b"),
                  _label("OTHER", "input", 60.0, 70.0, "c"))
    out = ohp._demoted(text, "N", "a")
    assert _kinds(out) == {"N": ["hierarchical_label", "label"], "OTHER": ["hierarchical_label"]}
    assert _anchors(out) == _anchors(text)
    assert out.count("\t(wire\n") == text.count("\t(wire\n")


def test_a_raised_label_is_counted_and_stays_raised():
    """SR-3146 writes a raised label as ``(justify left bottom)``. Such a port is one
    of the net's ports, and demoted it is still raised."""
    raised = _label("N", "input", 60.0, 40.0, "b").replace("(justify left)",
                                                           "(justify left bottom)")
    text = _sheet(_label("N", "input", 20.0, 60.0, "a"), raised)
    assert len(ohp._ports(text)["N"]) == 2
    out = ohp._demoted(text, "N", "a")
    assert _kinds(out) == {"N": ["hierarchical_label", "label"]}
    assert '(label "N"\n\t\t(at 60.0000 40.0000 0)\n' in out
    assert "(justify left bottom)" in out


def test_a_port_the_pass_cannot_read_is_named(tmp_path):
    """A block not in the emitter's form (here a different font size) is not demoted,
    and the net is named in ``kept`` rather than silently left with two ports."""
    odd = _label("N", "input", 60.0, 40.0, "b").replace("1.27 1.27", "2 2")
    text = _sheet(_label("N", "input", 20.0, 60.0, "a"), odd)
    assert ohp._unread(text, {"N"}) == [
        {"net": "N", "labels": 2,
         "why": "a hierarchical_label block is not in the emitter's form and was not read"}]
    assert ohp._unread(text, {"OTHER"}) == []
    sch = tmp_path / "s.kicad_sch"
    sch.write_text(text)
    report = ohp.one_port_per_net(sch, {"N": "input"})
    assert report["ports"] == [] and [k["net"] for k in report["kept"]] == ["N"]
    assert sch.read_text() == text
    assert ohp._unread(_SIX.read_text(), {"SDA", "SCL"}) == []


def test_a_sheet_with_one_port_per_net_is_not_touched(tmp_path):
    """No net has two: no report, and the file is byte-identical (no scoring, no
    kicad-cli — this is every sub-sheet the corpus had before #154)."""
    sch = tmp_path / "s.kicad_sch"
    text = _sheet(_label("A", "input", 20.0, 60.0, "a"), _label("B", "input", 60.0, 40.0, "b"))
    sch.write_text(text)
    assert ohp.one_port_per_net(sch, {"A": "input", "B": "input"}) is None
    assert sch.read_text() == text
    # ...and a net the caller did not name is not this pass's business.
    sch.write_text(_SIX.read_text())
    assert ohp.one_port_per_net(sch, {"NOT_ON_THE_SHEET": "input"}) is None
    assert sch.read_text() == _SIX.read_text()


@_needs_cli
def test_the_sensor_sheet_ships_one_port_per_net(tmp_path):
    """The issue's sheet through the pass: 6 ports become 2, the 4 others plain labels
    at the same anchors, the sheet's netlist unchanged (the guard asks KiCad), and no
    tier of the lex rises."""
    sch = tmp_path / "sensor.kicad_sch"
    before = _SIX.read_text()
    sch.write_text(before)
    report = ohp.one_port_per_net(sch, {"SDA": "bidirectional", "SCL": "output"})
    after = sch.read_text()
    assert report["guard"] == "passed" and not report.get("reverted"), report
    assert report["kept"] == []
    assert [(p["net"], p["demoted"]) for p in report["ports"]] == [("SCL", 2), ("SDA", 2)]
    assert {k: sorted(v) for k, v in _kinds(after).items()} == {
        "SCL": ["hierarchical_label", "label", "label"],
        "SDA": ["hierarchical_label", "label", "label"]}
    assert _anchors(after) == _anchors(before)
    assert tuple(report["lex_after"]) <= tuple(report["lex_before"]), report
    # Each port is the label the rule names: SCL is an output (rightmost), SDA
    # bidirectional (nearest an edge) — both at the J3 header on the right.
    for p in report["ports"]:
        xs = [float(a[1]) for a in _anchors(before) if a[0] == p["net"]]
        assert p["at"][0] == max(xs), p
    # Idempotent: a second run finds nothing to do.
    assert ohp.one_port_per_net(sch, {"SDA": "bidirectional", "SCL": "output"}) is None
    assert sch.read_text() == after


@_needs_cli
def test_a_changed_netlist_puts_the_sheet_back(tmp_path, monkeypatch):
    """The guard: if KiCad's partition of the sheet differs after the demotion, the
    file is restored and every net is reported as kept, with the reason."""
    sch = tmp_path / "sensor.kicad_sch"
    before = _SIX.read_text()
    sch.write_text(before)
    real = ohp._partition
    calls = []

    def moved(root):
        calls.append(1)
        return real(root) if len(calls) == 1 else frozenset({frozenset({("X", "1")})})
    monkeypatch.setattr(ohp, "_partition", moved)
    report = ohp.one_port_per_net(sch, {"SDA": "bidirectional", "SCL": "output"})
    assert report["guard"] == "failed" and report["reverted"] is True
    assert report["ports"] == []
    assert sorted(k["net"] for k in report["kept"]) == ["SCL", "SDA"]
    assert all(k["labels"] == 3 and "netlist" in k["why"] for k in report["kept"])
    assert sch.read_text() == before


def _erc_errors(sch: Path, out: Path) -> list[str]:
    subprocess.run(["kicad-cli", "sch", "erc", "--format", "json", "--severity-error",
                    "-o", str(out), str(sch)], check=False, capture_output=True, timeout=300)
    rep = json.loads(out.read_text())
    return [v["type"] for s in rep.get("sheets", []) for v in s.get("violations", [])]


@pytest.mark.slow
@_needs_cli
def test_sensor_node_builds_with_one_port_per_net_per_sheet(tmp_path):
    """The build the issue was found on, end to end. Every sub-sheet has at most one
    ``hierarchical_label`` per net, the project netlist is exact with no renamed net,
    and ERC has no error on the project. ``slow``: three sch_gd sub-sheets and a
    board, minutes on a loaded box."""
    from kicad_mcp.authoring import build_project
    spec = json.loads(_SPEC.read_text())
    res = build_project(spec, tmp_path, project_name="sensor_node", preserve_edits=False)
    assert res["ok"] is True
    part = res["netlist_partition"]
    assert part["ok"] is True and part["checked"] is True, part
    assert part["merged"] == [] and part["split"] == [] and part["renamed"] == [], part
    seen = {}
    for sub in res["sub_sheets"]:
        kinds = _kinds(Path(sub["path"]).read_text())
        for net in ("SDA", "SCL"):
            if net in kinds:
                assert kinds[net].count("hierarchical_label") == 1, (sub["name"], kinds[net])
                seen[sub["name"], net] = len(kinds[net])
        if any(len(kinds.get(n, ())) > 1 for n in ("SDA", "SCL")):
            report = sub["one_hier_port"]
            assert report["guard"] == "passed" and report["kept"] == [], report
    assert set(seen) == {("mcu", "SDA"), ("mcu", "SCL"), ("sensor", "SDA"), ("sensor", "SCL")}
    assert _erc_errors(tmp_path / "sensor_node.kicad_sch", tmp_path / "erc.json") == []
