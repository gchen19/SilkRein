"""SR-3635 — a lock re-pose must keep a net's label on the net's wire.

A lock rebuild (``build_project`` into a directory holding the earlier sheet)
moves each hand-moved part back and drags its wire ENDS from the old pin tips to
the new ones. On opamp_inverter, moving U1 alone slanted (or shortened) the
straight run from Rf.2 to U1.1 that the ``OUT`` label sat on, so the label was
left off the wire: the sheet's netlist named the net ``Net-(U1-Pin_1)``, the
board's pads said ``OUT``, and ``netlist_partition.ok`` was False on 28 of the U1
moves of a ±10.16 mm grid — with no reroute by the SR-1877 repair at all.

A second fault in the same drag: it moved elements pad by pad, so a part moved
along its own pin column by a multiple of the pitch dragged an element twice —
U1 down two pins carried pin 6's no-connect onto pin 8 (V+).
"""
from __future__ import annotations

import copy
import json
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path
from types import SimpleNamespace

import pytest
from silkroute.schematic.authoring.sch.lock_wire_square import (
    labels_on_copper,
    reattach_labels,
    square_dragged_wires,
)

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.sch_gd.ir import LabelGlyph, WireSeg
from kicad_mcp.authoring.sch_gd.verification import golden as gh
from tests.test_rebuild_spec_pose_3278 import _move_in_file, _positions

needs_kicad = pytest.mark.skipif(
    shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")


def _net_names(sch: Path) -> dict[tuple[str, str], str]:
    xml = sch.with_suffix(".net.xml")
    subprocess.run(["kicad-cli", "sch", "export", "netlist", "--format", "kicadxml",
                    "-o", str(xml), str(sch)], check=True, capture_output=True, timeout=120)
    return {(n.get("ref"), n.get("pin")): net.get("name")
            for net in ET.parse(xml).findall(".//net") for n in net.findall("node")}


def _rebuild_after_moving(tmp_path: Path, ref: str, dx: float, dy: float):
    spec = gh.load_spec("opamp_inverter")
    combo = json.loads((gh.GOLDEN_DIR / "opamp_inverter.combo.json").read_text())["combo"]
    build_project(spec, tmp_path, project_name="p", sch_gd_levers=combo)
    sch = tmp_path / "p.kicad_sch"
    _move_in_file(sch, ref, dx, dy)
    return sch, build_project(copy.deepcopy(spec), tmp_path, project_name="p",
                              sch_gd_levers=combo)


@needs_kicad
@pytest.mark.parametrize(("dx", "dy"), [
    (2.54, 0.0),       # across the OUT run: it slanted, the label stayed behind
    (0.0, -10.16),     # along it: the run shrank past the label
    (-10.16, -5.08),   # both
])
def test_hand_moved_u1_keeps_out_named_out(tmp_path, dx, dy):
    sch, res = _rebuild_after_moving(tmp_path, "U1", dx, dy)
    assert res["preserved_refs"] == ["U1"]                    # the lock path really ran
    part = res["netlist_partition"]
    assert part["renamed"] == [], part["renamed"]
    assert part["ok"] is True
    names = _net_names(sch)
    assert names[("U1", "1")].lstrip("/") == "OUT"
    assert names[("Rf", "2")].lstrip("/") == "OUT"


@needs_kicad
def test_a_move_down_the_pin_column_drags_each_no_connect_once(tmp_path):
    """U1 two pins down: the no-connects of pins 5-7 land on pins 5-7, not 7-8."""
    sch, res = _rebuild_after_moving(tmp_path, "U1", 0.0, 5.08)
    assert res["netlist_partition"]["ok"] is True
    (x, y), _rot = _positions(sch)["U1"]
    # Conn_01x08: pin k's tip at (x - 5.08, y - 7.62 + 2.54 (k - 1)).
    tips = {k: (round(x - 5.08, 2), round(y - 7.62 + 2.54 * (k - 1), 2)) for k in range(1, 9)}
    ncs = [(round(float(a), 2), round(float(b), 2)) for a, b in
           re.findall(r"\(no_connect\s*\(at ([-\d.]+) ([-\d.]+)\)", sch.read_text())]
    assert sorted(ncs) == sorted(tips[k] for k in (5, 6, 7))


def _res(wires, labels):
    return SimpleNamespace(geometry=SimpleNamespace(wires=wires, labels=labels),
                           parts={}, catalog=None)


def test_a_slanted_run_keeps_its_ends_and_reaches_the_pin_with_a_jog():
    w, lab = WireSeg(a=(0.0, 0.0), b=(0.0, 10.16), net="OUT"), LabelGlyph(at=(0.0, 7.62), net="OUT")
    res = _res([w], [lab])
    before = [(w.a, w.b)]
    w.b = (2.54, 10.16)                                       # the drag
    assert square_dragged_wires(res, before, ["U1"]) == {"squared": 1, "labels": 0}
    assert {(s.a, s.b) for s in res.geometry.wires} == {
        ((0.0, 0.0), (0.0, 10.16)), ((0.0, 10.16), (2.54, 10.16))}
    assert lab.at == (0.0, 7.62)


def test_a_shortened_run_carries_its_label_with_the_pin():
    w, lab = WireSeg(a=(0.0, 0.0), b=(0.0, 10.16), net="OUT"), LabelGlyph(at=(0.0, 7.62), net="OUT")
    res = _res([w], [lab])
    before = [(w.a, w.b)]
    w.b = (0.0, 5.08)
    assert square_dragged_wires(res, before, ["U1"]) == {"squared": 0, "labels": 1}
    assert lab.at == pytest.approx((0.0, 2.54))


def test_a_label_left_off_its_wire_goes_back_on_it():
    w, lab = WireSeg(a=(0.0, 0.0), b=(0.0, 10.16), net="OUT"), LabelGlyph(at=(0.0, 7.62), net="OUT")
    res = _res([w], [lab])
    was_on = labels_on_copper(res)
    w.a, w.b = (2.54, 0.0), (2.54, 10.16)                     # a reroute moved the run
    assert reattach_labels(res, was_on, ["U1"]) == 1
    assert lab.at == (2.54, 7.62)


def test_nothing_moves_without_a_moved_part():
    w, lab = WireSeg(a=(0.0, 0.0), b=(0.0, 10.16), net="OUT"), LabelGlyph(at=(9.0, 9.0), net="OUT")
    res = _res([w], [lab])
    assert square_dragged_wires(res, [(w.a, w.b)], []) == {"squared": 0, "labels": 0}
    assert reattach_labels(res, {id(lab)}, []) == 0
    assert lab.at == (9.0, 9.0)
