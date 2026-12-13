"""SR-2986 — the BGA fanout and the back-side decap placer hold a via's hole at
the board's via-only rule (SR-2956), and every pad-owned hole at the board-wide
one, as KiCad applies ``A.Type == 'Via' && (B.Type != 'Pad' || B.Pad_Type ==
'SMD')``.

Before, ``fanout_caps`` (stub vs a kept via's drill, new via vs a pad, new via
vs a track), ``fanout_stage._judge_segments`` (track vs a kept via's barrel)
and the two planners (``spec_via_sites`` for the decap placer and
``via_site_checker`` for the fanout) held every via hole at 0.25 mm on a JLC
board whose ``.kicad_dru`` passes 0.20. At 0.20 the placer found room on the
UFBGA-81 for a seventh cap (C8) and an edge-ring pose for C5 whose ground pad
hung past the box the fanout searches, so the fanout missed both: the ref-order
placer now takes only poses the fanout sees.

The unit tests use a 0.22 mm gap: inside the 0.20-0.25 band, so each one fails
at the old rule. The board-level DRC check is the bench record in the PR.
"""
from __future__ import annotations

import json
import warnings
from pathlib import Path
from types import SimpleNamespace

import pytest

from kicad_mcp.authoring.pcb.bga_escape import Ball, _site
from kicad_mcp.authoring.pcb.placement_board import BoardPad
from kicad_mcp.autorouter import fanout_caps, fanout_stage

FLOORS = {"min_clearance": 0.1, "min_hole_clearance": 0.25, "via_hole_clearance": 0.20,
          "min_hole_to_hole": 0.2}
CLASSES = {"Default": {"name": "Default", "clearance": 0.1, "track_width": 0.1,
                       "via_diameter": 0.3, "via_drill": 0.15}}
GAP = 0.22


def _check(floors=FLOORS):
    def check(ref, net, x, y, via, drill):
        return {"fits": True, "margin_mm": None, "in_pad": False, "pad": None}
    check.floors, check.classes = dict(floors), CLASSES
    return check


_BOARD = SimpleNamespace(net_class=lambda net: {"name": "Default"}, pads=[])


def _pad(x: float, *, drill: float = 0.0, w: float = 0.4) -> BoardPad:
    """A square pad of net B centred at ``(x, 0)``; a PTH one when ``drill``."""
    core = (x - w / 2, -w / 2, x + w / 2, w / 2)
    return BoardPad("J1", "1", "B", (x, 0.0), core, (0.0, 0.0), (w, w),
                    ("*.Cu",) if drill else ("B.Cu",), drill_mm=drill,
                    kind="thru_hole" if drill else "smd", core=core)


def _judge(pads=(), segs=(), vias=(), floors=FLOORS):
    return fanout_caps._Judge(_BOARD, _check(floors), list(pads), list(segs), list(vias))


# --- fanout_caps: a stub ------------------------------------------------------------

def test_a_stub_passes_a_kept_via_hole_at_the_via_rule():
    via = {"net": "B", "at": (0.0, 0.0), "size": 0.3, "drill": 0.15}
    y = GAP + 0.075 + 0.05                     # hole edge to track edge = GAP
    a, b = (-1.0, y), (1.0, y)
    assert _judge(vias=[via]).stub("A", "B.Cu", a, b, 0.1) is None
    old = _judge(vias=[via], floors=dict(FLOORS, via_hole_clearance=0.25))
    assert old.stub("A", "B.Cu", a, b, 0.1)["need_mm"] == 0.25


def test_a_stub_still_holds_a_pth_pads_hole_at_the_board_rule():
    pad = _pad(0.0, drill=0.3, w=0.3)          # copper = hole: the hole rule binds
    y = GAP + 0.15 + 0.05
    got = _judge(pads=[pad]).stub("A", "B.Cu", (-1.0, y), (1.0, y), 0.1)
    assert got is not None and got["rule"] == "min_hole_clearance"
    assert got["need_mm"] == 0.25 and got["actual_mm"] == pytest.approx(GAP, abs=1e-3)


# --- fanout_caps: a new via ---------------------------------------------------------

def test_a_new_via_hole_to_an_smd_pad_is_held_at_the_via_rule():
    x = 0.2 + GAP + 0.075                      # pad edge to via hole edge = GAP
    assert _judge(pads=[_pad(0.0)]).via("U1", "A", (x, 0.0), 0.3, 0.15) is None


def test_a_new_via_hole_to_a_pth_pad_is_held_at_the_board_rule():
    x = 0.2 + GAP + 0.075
    got = _judge(pads=[_pad(0.0, drill=0.2)]).via("U1", "A", (x, 0.0), 0.3, 0.15)
    assert got is not None and got["rule"] == "min_hole_clearance" and got["need_mm"] == 0.25


def test_a_new_via_hole_to_a_track_is_held_at_the_via_rule():
    seg = {"net": "B", "layer": "B.Cu", "start": (-1.0, 0.0), "end": (1.0, 0.0), "width": 0.1}
    y = 0.05 + GAP + 0.075
    assert _judge(segs=[seg]).via("U1", "A", (0.0, y), 0.3, 0.15) is None
    old = _judge(segs=[seg], floors=dict(FLOORS, via_hole_clearance=0.25))
    assert old.via("U1", "A", (0.0, y), 0.3, 0.15)["need_mm"] == 0.25


def test_a_board_without_the_via_rule_keeps_the_board_rule():
    floors = {k: v for k, v in FLOORS.items() if k != "via_hole_clearance"}
    seg = {"net": "B", "layer": "B.Cu", "start": (-1.0, 0.0), "end": (1.0, 0.0), "width": 0.1}
    got = _judge(segs=[seg], floors=floors).via("U1", "A", (0.0, 0.05 + GAP + 0.075), 0.3, 0.15)
    assert got is not None and got["need_mm"] == 0.25


# --- fanout_stage: an escape track against a kept via ------------------------------

def _judged(floors) -> dict:
    seg = {"net": "A", "layer": "B.Cu", "start": (-1.0, 0.05 + GAP + 0.075),
           "end": (1.0, 0.05 + GAP + 0.075), "width": 0.1}
    via = {"net": "B", "at": (0.0, 0.0), "size": 0.3, "drill": 0.15, "verdict": None}
    part = SimpleNamespace(ref="U1", side="F", to_local=lambda x, y: (x, y))
    fanout_stage._judge_segments("U1", [seg], [via], _check(floors),
                                 {"part": part, "balls": []}, _BOARD)
    return seg


def test_an_escape_track_passes_a_kept_via_barrel_at_the_via_rule():
    assert _judged(FLOORS)["verdict"] is None
    old = _judged(dict(FLOORS, via_hole_clearance=0.25))["verdict"]
    assert old["binding"]["rule"] == "min_hole_clearance" and old["binding"]["need_mm"] == 0.25


# --- bga_escape._site: another part's PTH pad in the ball field ----------------------

def test_the_site_check_spares_a_pth_field_pad_from_the_via_rule():
    probe = Ball("", (0.0, 0.0), (0.0, 0.0), True, "A")
    cls = dict(CLASSES["Default"])
    x = 0.2 + GAP + 0.075
    smd = Ball("J1.1", (x, 0.0), (0.4, 0.4), False, "B")
    pth = Ball("J1.1", (x, 0.0), (0.4, 0.4), False, "B", pth=True)
    assert _site(probe, 0.0, 0.0, [smd], cls, CLASSES, FLOORS, in_pad=False)["fits"]
    got = _site(probe, 0.0, 0.0, [pth], cls, CLASSES, FLOORS, in_pad=False)
    assert not got["fits"] and got["binding"]["need_mm"] == 0.25


# --- the planners and the placer on the HDI fixture --------------------------------

_FX = Path(__file__).resolve().parent / "datasets" / "bga_2549"
_HDI = "ufbga81_stm32u073_hdi"


def _stock() -> bool:
    from kicad_mcp.authoring.library_footprint import resolve_library_footprint_path
    return resolve_library_footprint_path(
        "Package_BGA:LFBGA-100_10x10mm_Layout10x10_P0.8mm")[0] is not None


@pytest.mark.skipif(not _stock(), reason="KiCad stock footprint libraries not installed")
def test_the_placer_and_the_fanout_read_the_via_rule_and_agree(tmp_path):
    from kicad_mcp.authoring import project_builder as pb
    from kicad_mcp.authoring.pcb.bga_escape import spec_via_sites, via_site_checker
    from kicad_mcp.authoring.pcb.placement_board import read_placed_board
    from kicad_mcp.authoring.pcb.spec_parse import parse_spec
    spec = json.loads((_FX / f"{_HDI}.spec.json").read_text())
    spec["board"]["backside_decouplers"] = True
    assert spec_via_sites(parse_spec(spec))["U1"]["floors"]["via_hole_clearance"] == 0.20
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        res = pb.build_project(spec, tmp_path, project_name=_HDI, schematic=False)
    assert res["ok"], res.get("error")
    under = res["placement"]["decouplers_under"]
    board = read_placed_board(res["files"]["pcb"])
    check, arrays = via_site_checker(res["files"]["pcb"], board=board)
    assert check.floors["via_hole_clearance"] == 0.20
    assert check.floors["min_hole_clearance"] == 0.25
    found = sorted(c.ref for c in fanout_caps.backside_caps(board, arrays["U1"], 0.5))
    assert found == sorted(under["placed_refs"]), (found, under["placed_refs"])
    # C8 fits only hanging a pad past the fanout's box: it stays off the array
    assert "past the box the fanout searches" in under["unfit"]["C8"], under["unfit"]
