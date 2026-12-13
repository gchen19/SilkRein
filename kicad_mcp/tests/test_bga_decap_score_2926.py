"""SR-2926 — ``placement.score`` counts the decouplers placed under a BGA.

``decap_underside.place_with_underside`` takes the back-side caps out of the
circuit, lets the cascade place the rest, then puts them back. Before this the
board's score (HPWL and the tiers) was the cascade's, over the board WITHOUT
those caps: moving every one of them would not have changed it, and
``decouplers_under.blind_spots`` said so. Now the score is taken over the whole
circuit, and a back-side cap conflicts only with parts on its own side.

The oracle is the SAVED board: HPWL recomputed from the pads KiCad will see,
grouped by the circuit's nets, with the scorer's own per-net weighting.
"""
from __future__ import annotations

import json
import math
import warnings
from dataclasses import replace
from pathlib import Path

import pytest

from kicad_mcp.authoring import project_builder as pb
from kicad_mcp.authoring.pcb.board_score import BoardScore, score_board
from kicad_mcp.authoring.pcb.decap_underside_score import rescore_with_underside
from kicad_mcp.authoring.pcb.placement_board import read_placed_board
from kicad_mcp.authoring.pcb.placer_cascade import place_board
from kicad_mcp.authoring.pcb.placer_types import BoardPlacerConfig
from kicad_mcp.authoring.pcb.spec_parse import parse_spec

_FX = Path(__file__).resolve().parent / "datasets" / "bga_2549"
FIXTURES = ("bga100_stm32f103", "bga216_stm32f429_sdram", "ufbga81_stm32u073_hdi")


def _stock() -> bool:
    from kicad_mcp.authoring.library_footprint import resolve_library_footprint_path
    return resolve_library_footprint_path(
        "Package_BGA:LFBGA-100_10x10mm_Layout10x10_P0.8mm")[0] is not None


pytestmark = pytest.mark.skipif(not _stock(), reason="KiCad stock footprints not installed")


def _spec(name: str, back: bool) -> dict:
    spec = json.loads((_FX / f"{name}.spec.json").read_text())
    if back:
        spec["board"]["backside_decouplers"] = True
    return spec


def _build(spec: dict, out: Path, name: str) -> dict:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        res = pb.build_project(spec, out, project_name=name, schematic=False)
    assert res["ok"], res.get("error")
    return res


def _saved_hpwl(pcb, nets) -> float:
    """The scorer's HPWL (per-net box over ``node_count - 1``), on saved pads."""
    board = read_placed_board(pcb)
    total = 0.0
    for net in nets:
        pts = []
        for ref, num in net.nodes:
            part = board.parts.get(str(ref))
            pad = next((p for p in part.pads if p.num == str(num)), None) if part else None
            if pad is not None:
                pts.append(pad.at)
        if pts:
            xs, ys = [p[0] for p in pts], [p[1] for p in pts]
            total += ((max(xs) - min(xs)) + (max(ys) - min(ys))) / max(1, len(net.nodes) - 1)
    return total


@pytest.mark.parametrize("name", FIXTURES)
def test_the_score_is_the_whole_boards(name, tmp_path):
    """Fails before SR-2926: the score was the board without the back-side caps
    (bga100 579.6 vs 569.2 over the whole board)."""
    spec = _spec(name, back=True)
    res = _build(spec, tmp_path, name)
    pl = res["placement"]
    under = pl["decouplers_under"]
    assert under["placed"] >= 5, under
    hpwl = pl["board_score"]["summary"]["hpwl"]
    want = _saved_hpwl(res["files"]["pcb"], parse_spec(spec).nets)
    assert hpwl == pytest.approx(want, abs=1e-2), (hpwl, want)
    assert under["hpwl_without_underside"] != pytest.approx(hpwl, abs=1e-2)
    # a cap under the BGA does not collide with the BGA, or any top-side part
    assert pl["board_score"]["summary"]["total"] == 0, pl["board_score"]["violations"]
    assert pl["legal"] is True
    assert not any(b.startswith("placement.score") for b in under["blind_spots"])


def test_a_top_side_board_scores_as_before(tmp_path):
    """Control: no cap asks for the back, so the cascade's score is the score
    (and it already matched the saved board)."""
    name = FIXTURES[0]
    spec = _spec(name, back=False)
    res = _build(spec, tmp_path, name)
    pl = res["placement"]
    assert "decouplers_under" not in pl
    want = _saved_hpwl(res["files"]["pcb"], parse_spec(spec).nets)
    assert pl["board_score"]["summary"]["hpwl"] == pytest.approx(want, abs=1e-2)


@pytest.fixture(scope="module")
def _placed():
    circuit = parse_spec(_spec(FIXTURES[0], back=True))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        bp = place_board(circuit, config=BoardPlacerConfig(backside_decouplers=True))
    refs = sorted(bp.report["decouplers_under"]["placed_refs"])
    return circuit, bp, refs


def _rescore(circuit, bp, refs, positions):
    return rescore_with_underside(
        BoardScore(), circuit.parts, positions, bp.rotations, bp.outline_bbox,
        circuit.nets, refs, bp.backside_refs)


def test_moving_a_backside_cap_moves_the_score(_placed):
    """The score now sees where the caps are: a cap pulled out past every
    other node of its nets lengthens the board. (HPWL is a bounding box: a cap
    moved INSIDE its rails' boxes changes nothing, which is why the report's
    ``decoupler_distances`` carries the pad-to-ball distance per cap.)"""
    circuit, bp, refs = _placed
    at = _rescore(circuit, bp, refs, bp.positions).hpwl
    assert at == pytest.approx(bp.score.hpwl)
    _x, y = bp.positions[refs[0]]
    moved = {**bp.positions, refs[0]: (bp.outline_bbox[0] - 20.0, y)}
    assert _rescore(circuit, bp, refs, moved).hpwl > at + 1.0
    # and the cap's distance to its ball is reported, on B.Cu
    row = bp.report["decoupler_distances"][refs[0]]
    assert row["layer"] == "B.Cu" and row["distance_mm"] <= 3.0, row


def test_a_backside_cap_conflicts_only_on_its_own_side(_placed):
    circuit, bp, refs = _placed
    # Without sides, every cap under U1 would overlap U1's courtyard.
    flat = score_board(circuit.parts, bp.positions, bp.rotations, bp.outline_bbox,
                       nets=circuit.nets)
    assert {r for v in flat.courtyard_overlaps for r in v.refs} >= {"U1", *refs}
    assert bp.score.courtyard_overlaps == []
    # Two back-side caps on top of each other DO conflict.
    a, b = refs[:2]
    stacked = {**bp.positions, b: bp.positions[a]}
    got = _rescore(circuit, bp, refs, stacked)
    pairs = [set(v.refs) for v in got.courtyard_overlaps]
    assert {a, b} in pairs, pairs
    assert all(p <= set(refs) | set(bp.backside_refs) for p in pairs), pairs


def test_a_cap_off_the_board_is_off_board(_placed):
    circuit, bp, refs = _placed
    _x0, y0, x1, _y1 = bp.outline_bbox
    off = {**bp.positions, refs[0]: (x1 + 10.0, y0 + 1.0)}
    got = _rescore(circuit, bp, refs, off)
    assert [v.refs for v in got.off_board_parts] == [[refs[0]]]
    assert not math.isclose(got.hpwl, bp.score.hpwl)


def test_nothing_under_an_array_leaves_the_score_alone():
    s = replace(BoardScore(), hpwl=12.5)
    assert rescore_with_underside(s, [], {}, {}, (0, 0, 1, 1), [], (), ()) is s


def test_refine_improvement_compares_like_with_like():
    """The refine ran without the caps under the array: its seed is compared
    with the final length over those same parts, not the whole board's."""
    from kicad_mcp.authoring.pcb.board_emit import _hpwl_before_after
    score = replace(BoardScore(), hpwl=90.0)
    rep = {"refine": {"seed_hpwl": 120.0},
           "decouplers_under": {"hpwl_without_underside": 100.0}}
    got = _hpwl_before_after(rep, score)
    assert got == {"before": 120.0, "after": 90.0, "improvement_pct": 16.7}
    assert _hpwl_before_after({"refine": {"seed_hpwl": 120.0}}, score)["improvement_pct"] == 25.0
    assert _hpwl_before_after({}, score) == {"before": None, "after": 90.0}
