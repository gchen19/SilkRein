"""SR-2136 — the shallow two-pad snap pairs SR-2115 left (bq25622).

The final grid snap rounds each part on its own, so two two-pad parts the
legalizer left in contact can each round toward the other: margins overlap
(0.10-0.22 mm), pads still a clearance apart. SR-2085 draws those margins as
KiCad courtyards, so each is a ``courtyards_overlap`` error.

SR-2126 repaired the pairs whose PADS met with a whole grid step. Stepping the
shallow ones a whole grid cost the golden board's C3 its second return via
(C1 walked 0.5 mm toward it). ``shallow_two_pad`` steps them only as far as
clears them, on a lattice a tenth of the grid. With nothing left after the
snap, the stage-3 refine has no overlap to trade either, and it no longer puts
C1 0.15 mm into U1.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.pcb.board_placer import _snap_to_grid_keeping_courtyards
from tests.conftest import seeded_footprints

sys.path.insert(0, str(Path(__file__).parent))

from test_envelopes_kept_2115 import (
    GRID,
    _board_overlaps,
    _overlaps,
    _parts,
    _snap,
)

CORPUS = Path(__file__).parent / "datasets/hand_authored_references"
LIB = Path(__file__).parent.parent / ("../packages/silkroute-layout/src/"
                                      "silkroute/layout/authoring/recipes/library")


# --- the snap repair ---------------------------------------------------------

@pytest.fixture(scope="module", autouse=True)
def _catalog_teardown():
    with seeded_footprints("WQFN-HR18__RYK_TEX"):
        yield


def _shallow_pair():
    parts = _parts("0402", "0402")
    before = {"X1": (0.0, 0.26), "X2": (0.0, 1.405)}       # legal by 5 um
    return parts, before


def test_shallow_two_pad_pair_steps_a_fraction_of_the_grid():
    parts, before = _shallow_pair()
    positions = _snap(before)
    assert _overlaps(parts, positions) == [("X1", "X2")]
    rep = _snap_to_grid_keeping_courtyards(
        parts, before, positions, {"X1": 0.0, "X2": 0.0}, GRID, set(before),
        two_pad=True, shallow_two_pad=True)
    assert _overlaps(parts, positions) == []
    assert len(rep) == 1 and rep[0]["moved"] is not None
    moved = rep[0]["moved"]
    step = abs(positions[moved][1] - _snap(before)[moved][1])
    assert 0.0 < step < GRID - 1e-9                        # not a whole grid step
    fine = GRID / 10
    assert abs(step / fine - round(step / fine)) < 1e-9    # on the fine lattice
    assert positions[moved][0] == _snap(before)[moved][0]  # one axis only


def test_shallow_needs_two_pad():
    """``shallow_two_pad`` alone is SR-2062's default contract, unchanged."""
    parts, before = _shallow_pair()
    positions = _snap(before)
    assert _snap_to_grid_keeping_courtyards(
        parts, before, positions, {"X1": 0.0, "X2": 0.0}, GRID, set(before),
        shallow_two_pad=True) == []
    assert positions == _snap(before)


# --- the boards the issue found ----------------------------------------------

def _corpus_build(tmp_path, **kw):
    import test_bq25622_genuine as bq

    bq._register()
    spec = json.loads((CORPUS / "bq25622/spec.json").read_text())
    lib = json.loads((LIB / "bq25622.json").read_text())
    res = build_project(spec, tmp_path / "p", project_name="bq", schematic=False,
                        place_board=True, layout_recipes=[lib],
                        extra_lib_symbols=bq.LIB_SYMBOLS, **kw)
    return spec, res["files"]["pcb"]


def test_bq25622_recipe_pullups_clear(tmp_path):
    """R1/R2 (0402/0402) came out 0.14 mm into each other."""
    spec, pcb = _corpus_build(tmp_path)
    assert _board_overlaps(spec, pcb) == []


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_bq25622_stage3_input_cap_clears_the_ic(tmp_path, seed):
    """Stage-3 (refine on): C1 came out 0.151 mm into U1's WQFN envelope."""
    spec, pcb = _corpus_build(tmp_path, refine_seed=seed, place_considerations=True)
    assert _board_overlaps(spec, pcb) == []


def test_bq25622_golden_strategic_board_caps_clear(tmp_path):
    """Golden recipe + strategic copper: C1/C2 and C4/C5 at 0.10 mm. C3's two
    return vias are ``test_full_strategic_copper_is_complete``'s to keep."""
    import test_bq25622_genuine as bq

    pcb, _res = bq._build_flags(tmp_path, hot_loop_wiring=True, return_vias=True,
                                thermal_via_field=True, wide_net_vias=True)
    assert _board_overlaps(bq._spec(), pcb) == []
