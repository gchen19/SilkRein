"""SR-3240 — ``score_datasheet_intent`` finds the copper of a net SR-2943 renamed.

Since SR-2943 a spec net with a KiCad auto-name (``Net-(U1-Pad16)``) can reach the
board under KiCad's own name for the same pins (``Net-(U1-SW)``). The copper tier of
``score_datasheet_intent`` (``grade_datasheet_placement``) read vias, zones and track
widths keyed by the BOARD's net names and looked each recipe net up by the SPEC's
name, so a followed net read as no vias / no pour / no track: the SW inner-drop vias
counted 0, the SW pour was missed, and a tracked-only VBUS conductor went N/A.

The followed board is made the way the build makes it — the build's own rename
(``board_schematic_sync._apply_whole_net_moves``) applied to a board carrying the
spec's names — and the oracle is the grade of the same board with no rename: a
followed net is the same copper under another name. Sibling readers: SR-3170
(``tests/test_followed_net_readers_3170.py``).
"""
from __future__ import annotations

import copy
from pathlib import Path

import pytest
from silkroute.layout.authoring.pcb.board_schematic_sync import _apply_whole_net_moves

from kicad_mcp.analysis.pdn import trace_min_width_mm
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.recipes import (
    bind_recipe,
    library_recipe,
    score_datasheet_intent,
)
from tests.conftest import seeded_footprints

from . import test_bq25622_genuine as bq
from .test_datasheet_intent import GOLD_BQ, GOLDEN_BQ, _stamp_segment

# plain spec name -> (the spec's auto-name, KiCad's name for the pins on the board)
FOLLOW = {"SW": ("Net-(U1-Pad16)", "Net-(U1-SW)"),
          "VBUS": ("Net-(U1-Pad18)", "Net-(U1-VBUS)")}


@pytest.fixture(scope="module", autouse=True)
def _catalog_teardown():
    with seeded_footprints("WQFN-HR18__RYK_TEX"):
        yield


def _grade(pcb: Path, spec: dict):
    bq._register()
    circ = parse_spec(spec, strict=True)
    bound = bind_recipe(circ, library_recipe("bq25622"))[0]
    return score_datasheet_intent(pcb, bound, circ, side_map=GOLDEN_BQ,
                                  part="bq25622", plane_depth_mm=0.2)


def _followed_spec() -> dict:
    spec = copy.deepcopy(bq._spec())
    for net in spec["nets"]:
        if net["name"] in FOLLOW:
            net["name"] = FOLLOW[net["name"]][0]
    return spec


def _copper(score) -> list[tuple]:
    """The copper tier with each net shown by its plain name."""
    plain = {s: p for p, (s, _b) in FOLLOW.items()}

    def nets(c):
        return [plain.get(n, n) for n in c.nets]
    return [(c.archetype, nets(c), c.applicable, c.measured, c.threshold,
             c.margin, c.satisfied)
            for c in score.checks if c.tier == "copper"]


def test_the_copper_tier_finds_a_followed_pour_and_its_vias(tmp_path):
    """SW is poured on F.Cu and In1.Cu and vias'd down; VBUS is stamped tracked-only
    so its conductor check reads the track widths. Before: the SW inner-drop vias
    0 and SW's inner pour missed; VBUS 'no routed trace or pour on net'."""
    width = round(trace_min_width_mm(3.2, external=True) + 0.5, 3)
    base_pcb = tmp_path / "base.kicad_pcb"
    base_pcb.write_text(_stamp_segment(GOLD_BQ.read_text(), "VBUS", width))
    base = _grade(base_pcb, bq._spec())

    moved = tmp_path / "followed.kicad_pcb"
    moved.write_text(_apply_whole_net_moves(
        base_pcb.read_text(), {p: b for p, (_s, b) in FOLLOW.items()}))
    assert '"SW"' not in moved.read_text() and '"Net-(U1-SW)"' in moved.read_text()
    got = _grade(moved, _followed_spec())

    want = _copper(base)
    assert any(a == "via_stitch" and sat for (a, _n, _ap, _m, _t, _mg, sat) in want)
    vbus = next(c for c in want if c[0] == "conductor" and c[1] == ["VBUS"])
    assert vbus[2] and vbus[3] == width, vbus     # graded on the stamped track
    assert _copper(got) == want
    assert got.copper_score == base.copper_score
