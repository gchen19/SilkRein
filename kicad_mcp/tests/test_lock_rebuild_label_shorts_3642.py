"""SR-3642 items 2 and 3 — a lock rebuild after a hand move must not short or rename nets.

Both are a label anchor landing on another net's wire, which KiCad connects:

* ams1117, U1 moved 5.08 mm down: the drag slanted the VOUT run from C2 to U1.2
  into a diagonal no L could replace, and the diagonal ran through the ``VIN``
  label at C1.1 — VIN and VOUT one net, the build refused (``strict_net_merge``).
  ``lock_wire_square.unseat_from_foreign_wires`` now moves such a label onto a
  clear point of its own net.
* opamp_inverter, Rf moved (-5.08..-10.16, +10.16): Rf.2's tip came to rest inside
  the NINV run (no dot, so KiCad keeps them apart). ``one_global_label`` took that
  run as OUT's own wire and offered Rf.2's tip for OUT's new flag; the flag joined
  OUT to NINV, the promotion guard put the whole sheet back, and every net came out
  ``/X`` on the schematic against ``X`` on the board.
"""
from __future__ import annotations

import copy
import json
import shutil
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path
from types import SimpleNamespace

import pytest
from silkroute.schematic.authoring.sch.lock_wire_square import unseat_from_foreign_wires
from silkroute.schematic.authoring.sch.one_global_label import _net_wires

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.sch_gd.ir import LabelGlyph, WireSeg
from kicad_mcp.authoring.sch_gd.verification import golden as gh
from tests.test_rebuild_spec_pose_3278 import _move_in_file

needs_kicad = pytest.mark.skipif(
    shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")


def _net_names(sch: Path) -> dict[tuple[str, str], str]:
    xml = sch.with_suffix(".net.xml")
    subprocess.run(["kicad-cli", "sch", "export", "netlist", "--format", "kicadxml",
                    "-o", str(xml), str(sch)], check=True, capture_output=True, timeout=120)
    return {(n.get("ref"), n.get("pin")): net.get("name")
            for net in ET.parse(xml).findall(".//net") for n in net.findall("node")}


def _rebuild_after_moving(tmp_path: Path, fixture: str, ref: str, dx: float, dy: float):
    spec = gh.load_spec(fixture)
    combo = json.loads((gh.GOLDEN_DIR / f"{fixture}.combo.json").read_text())["combo"]
    build_project(spec, tmp_path, project_name="p", sch_gd_levers=combo)
    sch = tmp_path / "p.kicad_sch"
    _move_in_file(sch, ref, dx, dy)
    return sch, build_project(copy.deepcopy(spec), tmp_path, project_name="p",
                              sch_gd_levers=combo)


@needs_kicad
@pytest.mark.parametrize("dx", [-10.16, -7.62, -5.08])
def test_rf_on_the_ninv_run_keeps_every_net_name(tmp_path, dx):
    sch, res = _rebuild_after_moving(tmp_path, "opamp_inverter", "Rf", dx, 10.16)
    assert res["preserved_refs"] == ["Rf"]                    # the lock path really ran
    part = res["netlist_partition"]
    assert part["renamed"] == [], part["renamed"]
    assert part["ok"] is True
    names = _net_names(sch)
    assert names[("Rf", "1")] == "NINV"
    assert names[("Rf", "2")] == "OUT"
    assert names[("U1", "8")] == "V+"


@needs_kicad
def test_ams1117_u1_down_two_pins_does_not_short_vin_to_vout(tmp_path):
    sch, res = _rebuild_after_moving(tmp_path, "ams1117", "U1", 0.0, 5.08)  # refused before
    assert res["preserved_refs"] == ["U1"]
    part = res["netlist_partition"]
    assert part["merged"] == [] and part["renamed"] == [] and part["ok"] is True
    names = _net_names(sch)
    assert names[("U1", "3")] == names[("C1", "1")] == "VIN"
    assert names[("U1", "2")] == names[("C2", "1")] == "VOUT"


def _res(wires, labels):
    return SimpleNamespace(geometry=SimpleNamespace(wires=wires, labels=labels),
                           parts={}, catalog=None)


def test_a_label_a_foreign_diagonal_runs_through_moves_onto_its_own_wire():
    own = WireSeg(a=(0.0, 0.0), b=(10.16, 0.0), net="VIN")
    diag = WireSeg(a=(-10.16, -2.54), b=(10.16, 2.54), net="VOUT")   # through (0, 0)
    lab = LabelGlyph(at=(0.0, 0.0), net="VIN")
    assert unseat_from_foreign_wires(_res([own, diag], [lab]), ["U1"]) == 1
    x, y = lab.at
    assert y == 0.0 and 0.0 < x <= 10.16                       # still on VIN's run
    # and a grid pitch clear of the diagonal
    assert abs(y - (x * 2.54 / 10.16)) >= 1.27 - 1e-6


def test_a_label_on_its_own_wire_alone_stays_put():
    own = WireSeg(a=(0.0, 0.0), b=(10.16, 0.0), net="VIN")
    other = WireSeg(a=(0.0, 5.08), b=(10.16, 5.08), net="VOUT")
    lab = LabelGlyph(at=(0.0, 0.0), net="VIN")
    assert unseat_from_foreign_wires(_res([own, other], [lab]), ["U1"]) == 0
    assert unseat_from_foreign_wires(
        _res([own, WireSeg(a=(-5.0, -5.0), b=(5.0, 5.0), net="VOUT")], [lab]), []) == 0
    assert lab.at == (0.0, 0.0)


def _wire(a, b) -> str:
    return f"\t(wire\n\t\t(pts (xy {a[0]:.4f} {a[1]:.4f}) (xy {b[0]:.4f} {b[1]:.4f}))\n\t)\n"


def test_a_pin_tip_inside_another_run_does_not_make_it_the_nets_own():
    tip = (153.67, 100.33)                                     # Rf.2, OUT
    text = (_wire((140.97, 100.33), (156.21, 100.33))          # NINV, through the tip
            + _wire(tip, (153.67, 104.14)))                    # OUT, from the tip
    own, foreign = _net_wires(text, [tip])
    assert own == [(tip, (153.67, 104.14))]
    assert foreign == [((140.97, 100.33), (156.21, 100.33))]
    # with a dot on the tip KiCad joins them, and so does the walk
    dotted = text + f"\t(junction\n\t\t(at {tip[0]:.4f} {tip[1]:.4f})\n"
    own, foreign = _net_wires(dotted, [tip])
    assert len(own) == 2 and foreign == []
