"""SR-3659 — a lock rebuild after a hand move must not open a spec net.

Since SR-3656 ``strict_net_merge`` refuses a split, so both of these hand moves failed:

* lmr33630, C2 moved (-10.16, +5.08): the drag slanted C2's VIN stub into a diagonal
  no L could replace, with the net's only label on its far end. ``reattach_labels``
  read a label on a slanted wire as off copper and moved it onto another VIN wire,
  leaving the diagonal — and C2.1 — cut off: VIN = [C1.1, U1.2, U1.3] | [C2.1].
  ``lock_wire_square._on_net_copper`` now counts a slanted wire.
* oos_reroute, C1 moved (+7.62, +5.08): the placer stacks J1 on C1 pin on pin, so
  the ``+5V`` and ``GND`` glyphs on the shared tips were J1's only connection, and
  the drag took them with C1. ``lock_pin_stitch`` records such stacked pins before
  the re-pose and wires each left-behind pin to its partner's new tip.

The control for each: a rebuild with no hand move rewrites the same sheet.
"""
from __future__ import annotations

import copy
import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest
from silkrein.schematic.authoring.sch.lock_wire_square import labels_on_copper

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.sch_gd.ir import LabelGlyph, WireSeg
from kicad_mcp.authoring.sch_gd.verification import golden as gh
from tests.test_rebuild_spec_pose_3278 import _move_in_file

needs_kicad = pytest.mark.skipif(
    shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")

_OOS = Path(__file__).parent / "data" / "build_latency_3260" / "oos_reroute.json"


def _lmr():
    combo = json.loads((gh.GOLDEN_DIR / "lmr33630.combo.json").read_text())["combo"]
    return gh.load_spec("lmr33630"), {"sch_gd_levers": combo}


def _oos():
    return json.loads(_OOS.read_text())["spec"], {}


_CASES = {"lmr33630_C2": (_lmr, "C2", -10.16, 5.08),
          "oos_reroute_C1": (_oos, "C1", 7.62, 5.08)}


def test_a_label_on_a_slanted_wire_is_on_copper():
    """The unit half of the lmr33630 case: a label at the far end of a drag's
    diagonal is on its net's copper, and one off it is not."""
    wires = [WireSeg(a=(10.0, 10.0), b=(20.0, 15.08), net="VIN")]
    on, off = LabelGlyph(at=(20.0, 15.08), net="VIN"), LabelGlyph(at=(20.0, 10.0), net="VIN")
    res = SimpleNamespace(geometry=SimpleNamespace(wires=wires, labels=[on, off]))
    assert labels_on_copper(res) == {id(on)}


@needs_kicad
@pytest.mark.parametrize("case", sorted(_CASES))
def test_the_hand_move_rebuilds_with_no_split(tmp_path, case):
    load, ref, dx, dy = _CASES[case]
    spec, kw = load()
    kw = {**kw, "sheet_layout": "search"}               # #366: the lock passes of that engine
    build_project(copy.deepcopy(spec), tmp_path, project_name="p", **kw)
    _move_in_file(tmp_path / "p.kicad_sch", ref, dx, dy)
    res = build_project(copy.deepcopy(spec), tmp_path, project_name="p", **kw)  # refused before
    assert res["preserved_refs"] == [ref]                     # the lock path really ran
    assert res["strict_defaults"]["strict_net_merge"] is True
    part = res["netlist_partition"]
    assert part["checked"] is True
    assert part["split"] == [] and part["merged"] == [], part


@needs_kicad
@pytest.mark.parametrize("case", sorted(_CASES))
def test_a_rebuild_without_a_move_rewrites_the_same_sheet(tmp_path, case):
    load, _ref, _dx, _dy = _CASES[case]
    spec, kw = load()
    kw = {**kw, "sheet_layout": "search"}               # #366: the lock passes of that engine
    build_project(copy.deepcopy(spec), tmp_path, project_name="p", **kw)
    first = (tmp_path / "p.kicad_sch").read_bytes()
    res = build_project(copy.deepcopy(spec), tmp_path, project_name="p", **kw)
    assert res["preserved_refs"] == []
    assert (tmp_path / "p.kicad_sch").read_bytes() == first
