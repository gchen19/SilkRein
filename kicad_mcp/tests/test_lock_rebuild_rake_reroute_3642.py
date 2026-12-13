"""SR-3642 item 1 — a lock rebuild after a hand move reroutes the runs left raking a pin stub.

The lock re-pose drags each wire END onto the moved part's new pin tip and leaves
the rest of the run where it was. On opamp_inverter, U1 moved left puts its pin
stubs on the wires that ran just outside its old tips, and the emit-block refused
the build (``strict_wire_on_pin``). ``lock_rake_reroute.reroute_stub_rakes`` now
redraws such a run to leave the pin along its stub's outward direction, clear of
bodies, stubs and every other net — or leaves it, and the build still refuses.
"""
from __future__ import annotations

import copy
import json
import shutil
import subprocess
import xml.etree.ElementTree as ET
from itertools import pairwise
from pathlib import Path

import pytest
from silkroute.schematic.authoring.sch import lock_rake_reroute as lrr

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.sch_gd.verification import golden as gh
from tests.test_rebuild_spec_pose_3278 import _move_in_file

needs_kicad = pytest.mark.skipif(
    shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")

#: opamp_inverter's U1 pins and the spec net on each.
_U1_NETS = {"1": "OUT", "2": "NINV", "3": "PINV", "4": "V-", "8": "V+"}


def _net_names(sch: Path) -> dict[tuple[str, str], str]:
    xml = sch.with_suffix(".net.xml")
    subprocess.run(["kicad-cli", "sch", "export", "netlist", "--format", "kicadxml",
                    "-o", str(xml), str(sch)], check=True, capture_output=True, timeout=120)
    return {(n.get("ref"), n.get("pin")): net.get("name")
            for net in ET.parse(xml).findall(".//net") for n in net.findall("node")}


def _rebuild_after_moving(tmp_path: Path, dx: float, dy: float):
    spec = gh.load_spec("opamp_inverter")
    combo = json.loads((gh.GOLDEN_DIR / "opamp_inverter.combo.json").read_text())["combo"]
    build_project(spec, tmp_path, project_name="p", sch_gd_levers=combo)
    sch = tmp_path / "p.kicad_sch"
    _move_in_file(sch, "U1", dx, dy)
    return sch, build_project(copy.deepcopy(spec), tmp_path, project_name="p",
                              sch_gd_levers=combo)


@needs_kicad
@pytest.mark.parametrize(("dx", "dy"), [(-2.54, -2.54), (-2.54, -5.08), (-2.54, -10.16)])
def test_a_left_move_of_u1_is_rerouted_not_refused(tmp_path, dx, dy):
    # each of these was refused on 069d580a: "LETHAL wire-on-pin (pin-stub rake)"
    sch, res = _rebuild_after_moving(tmp_path, dx, dy)
    assert res["preserved_refs"] == ["U1"]                    # the lock path really ran
    assert res.get("lethal_wire_on_pin") in (None, [])
    part = res["netlist_partition"]
    assert part["merged"] == [] and part["renamed"] == [] and part["ok"] is True
    names = _net_names(sch)
    for pad, net in _U1_NETS.items():
        assert names[("U1", pad)] == net, (pad, names[("U1", pad)])


@needs_kicad
def test_a_move_with_no_clean_route_is_still_refused(tmp_path):
    # U1 2.54 mm left: the V- run is pinned between Cvn's body and U1's tips and
    # boxes U1.2 in, so NINV has no route that crosses nothing — keep refusing.
    with pytest.raises(ValueError, match="pin-stub rake"):
        _rebuild_after_moving(tmp_path, -2.54, 0.0)


@needs_kicad
def test_a_part_dropped_on_another_is_left_refused(tmp_path):
    # U1 5.08 mm left and 5.08 mm down puts its pins on Cvn's body. A clean run
    # exists for each rake, but no route makes that sheet right: nothing is
    # redrawn, and the rakes keep the build refused as on 069d580a.
    with pytest.raises(ValueError, match="pin-stub rake"):
        _rebuild_after_moving(tmp_path, -5.08, 5.08)


# --- the search itself, on a hand-made board ------------------------------------

def _board(tips, boxes=(), glyphs=()):
    b = object.__new__(lrr._Board)
    b.tips = {lrr._key(k): v for k, v in tips.items()}
    b.stub_tips = dict(b.tips)
    b.boxes = list(boxes)
    b.net_pins = {}
    b.glyphs = list(glyphs)
    b.power = []
    b.no_connects = []
    return b


_LEFT = (-1.0, 0.0)
_TIPS = {(10.16, 10.16): ("U1", "1", _LEFT), (10.16, 12.7): ("U1", "2", _LEFT)}
_BODY = (13.97, 8.89, 17.78, 13.97)


def test_a_wire_across_a_stub_rakes_it_and_the_one_ending_on_the_tip_does_not():
    tip = (10.16, 10.16)
    assert lrr._rakes((11.43, 7.62), (11.43, 12.7), tip, _LEFT)        # across the stub
    assert not lrr._rakes((8.89, 7.62), (8.89, 12.7), tip, _LEFT)      # beyond the tip
    assert not lrr._rakes((11.43, 10.16), tip, tip, _LEFT)             # ends on it
    assert lrr._inward((11.43, 12.7), (10.16, 12.7), (10.16, 12.7), _LEFT)
    assert not lrr._inward((7.62, 12.7), (10.16, 12.7), (10.16, 12.7), _LEFT)


def test_the_new_run_leaves_the_pin_outward_and_touches_no_other_net():
    board = _board(_TIPS, boxes=[_BODY])
    start = (11.43, 5.08)                        # a junction right of the tip column
    foreign = [((6.35, 2.54), (6.35, 7.62), "OTHER")]
    route = lrr._best_route([start], [(10.16, 12.7)], "N", board, foreign)
    assert route is not None
    assert route[-1] == (10.16, 12.7)
    prev = route[-2]
    assert prev[1] == 12.7 and prev[0] < 10.16                 # comes in from the left
    for p, q in pairwise(route):
        for k, (_r, _pad, u) in board.tips.items():
            assert not lrr._rakes(p, q, k, u)
        assert lrr._touch(p, q, *foreign[0][:2]) == []


def test_no_clean_route_gives_none():
    board = _board(_TIPS, boxes=[_BODY])
    # a foreign wall one pitch out of the pins, from far above to far below
    wall = [((8.89, -30.0), (8.89, 50.0), "OTHER"), ((-30.0, 50.0), (60.0, 50.0), "OTHER"),
            ((-30.0, -30.0), (60.0, -30.0), "OTHER")]
    assert lrr._best_route([(11.43, 5.08)], [(10.16, 12.7)], "N", board, wall) is None
