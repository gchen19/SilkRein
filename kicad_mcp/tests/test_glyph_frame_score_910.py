"""#910 — the power-glyph descent pays for the part of a score its gate reads, and for a
pose or an unmoved symbol once. No sheet moves.

A 16-part sheet took 36 minutes: every trial build of the search ran this descent, and the
descent rebuilt and scored the whole sheet up to three times per move, refused ones
included. Every test here compares the cheap answer with the from-scratch one.
"""
from __future__ import annotations

import random
from collections import Counter
from dataclasses import replace
from types import SimpleNamespace

import pytest
from silkrein.schematic.authoring.sch_gd.layer1_geometry import glyph_frame_score as gfs

from kicad_mcp.authoring.sch import overlap_index as oi
from kicad_mcp.authoring.sch.obstacle_pool import Kind, Obstacle
from kicad_mcp.authoring.sch_gd.glue import _run_once
from kicad_mcp.authoring.sch_gd.ir import LabelGlyph, PowerSym
from kicad_mcp.authoring.sch_gd.verification import golden

#: (fixture, the levers that turn the descent on, with and without safety objectives)
CASES = {
    "plain": ("bq25622_charger", {"power_glyph_refine": True}),
    "safety": ("four_sided_chip", {"power_glyph_refine": True, "power_glyph_destack": True,
                                   "power_glyph_avoid_pierce": True,
                                   "power_glyph_avoid_body_overlap": True}),
}


def _emit(case: str) -> str:
    fixture, levers = CASES[case]
    return golden._serialize(_run_once(golden.load_spec(fixture), **levers))


@pytest.fixture(scope="module", params=list(CASES))
def run(request):
    """One build per case: its sheet, the frames asked for and the parts computed."""
    seen = SimpleNamespace(case=request.param, asked=0, parts=Counter(), scorers=[])
    mp = pytest.MonkeyPatch()
    real_frame, real_compute = gfs.GlyphScorer.frame, gfs.GlyphScorer.compute

    def frame(self):
        seen.asked += 1
        if self not in seen.scorers:
            seen.scorers.append(self)
        return real_frame(self)

    def compute(self, name, pool, known):
        seen.parts[name] += 1
        return real_compute(self, name, pool, known)

    mp.setattr(gfs.GlyphScorer, "frame", frame)
    mp.setattr(gfs.GlyphScorer, "compute", compute)
    try:
        seen.sheet = _emit(request.param)
    finally:
        mp.undo()
    return seen


def test_a_refused_move_is_not_priced_and_a_repeated_pose_is_not_scored(run):
    repeats = sum(s.repeats for s in run.scorers)
    assert run.asked > 100
    assert run.parts["safety"] <= run.asked - repeats
    assert run.parts["cost"] < 0.8 * run.parts["safety"], run.parts
    if run.case == "safety":
        assert run.parts["pierce"] < run.parts["safety"], run.parts


def test_the_sheet_is_the_one_the_shadow_recomputes(run, monkeypatch):
    """Every part of every frame against a pool and a score that reuse nothing."""
    monkeypatch.setenv("KICAD_MCP_GLYPH_FRAME_SHADOW", "1")
    assert _emit(run.case) == run.sheet


def test_the_sheet_is_the_one_no_memo_and_no_early_stop_give(run, monkeypatch):
    """As before #910: every pose built and scored whole, whatever its first part says."""
    def whole(self):
        frame = gfs.Frame(self)
        pool, frame._pool = self.build_pool(reuse=False), None
        frame._known = {name: self._compute(name, pool, {}, None) for name in gfs._PARTS}
        return frame

    monkeypatch.setattr(gfs.GlyphScorer, "frame", whole)
    assert _emit(run.case) == run.sheet


def test_the_shadow_catches_a_part_that_moved(monkeypatch):
    monkeypatch.setenv("KICAD_MCP_GLYPH_FRAME_SHADOW", "1")
    scorer = _scorer()
    monkeypatch.setattr(scorer, "build_pool", lambda reuse=True: reuse)
    monkeypatch.setattr(scorer, "_compute", lambda name, pool, known, cache: pool)
    with pytest.raises(AssertionError, match="glyph frame cost"):
        _ = scorer.frame().cost


# ---- the frame memo ---------------------------------------------------------

def _scorer():
    geometry = SimpleNamespace(
        wires=[], no_connects=[], labels=[LabelGlyph((0.0, 0.0), "A")],
        power_symbols=[PowerSym((1.0, 1.0), "GND", sym_at=(1.0, 3.0),
                                stub=[(1.0, 1.0), (1.0, 3.0)])])
    return gfs.GlyphScorer(geometry, {}, None, driven_power_nets=frozenset(), weights=None,
                           modes=gfs.Modes(), crossing_cost=lambda pool: 0.0)


def test_a_moved_glyph_or_label_is_a_new_frame_and_moving_it_back_is_the_old_one():
    scorer = _scorer()
    ps, lab = scorer._geometry.power_symbols[0], scorer._geometry.labels[0]
    first = scorer.frame()
    ps.sym_at = (1.0, 5.0)
    moved = scorer.frame()
    ps.sym_at, lab.rotation = (1.0, 3.0), 90.0
    turned = scorer.frame()
    lab.rotation = 0.0
    assert scorer.frame() is first
    assert len({id(first), id(moved), id(turned)}) == 3
    scorer.forget()
    assert scorer.frame() is not first


def test_a_part_asked_for_later_is_computed_from_a_new_pool(monkeypatch):
    """The memo keeps answers, never pools: a frame met again rebuilds for a new part."""
    scorer, built = _scorer(), []
    monkeypatch.setattr(scorer, "build_pool", lambda reuse=True: built.append(1) or "pool")
    monkeypatch.setattr(scorer, "_compute", lambda name, pool, known, cache: (name,) * 4)
    ps = scorer._geometry.power_symbols[0]
    frame = scorer.frame()
    assert (frame.lex, frame.ids, frame.cost) == ("safety", "safety", ("cost",) * 4)
    assert built == [1]
    ps.sym_at = (1.0, 5.0)
    scorer.frame()
    ps.sym_at = (1.0, 3.0)
    again = scorer.frame()
    assert (again.lex, again.pierce) == ("safety", ("pierce",) * 4)
    assert built == [1, 1]


def test_the_memo_is_bounded_and_skips_an_unhashable_point(monkeypatch):
    monkeypatch.setattr(gfs, "MAX_FRAMES", 8)
    scorer = _scorer()
    lab = scorer._geometry.labels[0]
    for i in range(30):
        lab.at = (float(i), 0.0)
        scorer.frame()
    assert len(scorer._frames) <= 8
    lab.at = [1.0, 2.0]
    assert scorer.frame() is not scorer.frame()


def test_the_objectives_own_lethals_leave_the_guard():
    kinds = [gfs.STACK_KIND, gfs.BODY_KIND, "net_merge"]
    lethal = [SimpleNamespace(kind=SimpleNamespace(value=k), items=(k, "x")) for k in kinds]
    score = SimpleNamespace(lethal=lethal, all=lambda: lethal, lex_tuple=lambda: (3, 1, 0, 0))
    assert gfs.safety_of(score, gfs.Modes(pierce=True)) == ((3, 1, 0, 0), 0, 0, frozenset())
    lex, stack, body, ids = gfs.safety_of(score, gfs.Modes(stack=True, body=True))
    assert (lex, stack, body) == ((1, 1, 0, 0), 1, 1)
    assert ids == {("net_merge", ("net_merge", "x"))}


# ---- the overlapping pairs carried between poses ------------------------------

def _boxes(n, seed=0):
    rng = random.Random(seed)
    out = []
    for i in range(n):
        x, y = rng.uniform(0, 60), rng.uniform(0, 60)
        out.append(Obstacle(uuid=f"w{i}", kind=Kind.WIRE_SEGMENT, name="N", anchor=(x, y),
                            bbox=(x, y, x + rng.uniform(1, 12), y + 0.1)))
    return out


def _renamed(obs):
    return [replace(o, uuid=f"w{i}") for i, o in enumerate(obs)]


def _edited(obs, rng):
    """``obs`` with a few obstacles gone, doubled elsewhere or overwritten by another."""
    now = list(obs)
    for _ in range(rng.randint(1, 4)):
        i, j, how = rng.randrange(len(now)), rng.randrange(len(now)), rng.randrange(3)
        if how == 0:
            del now[i]
        elif how == 1:
            now.insert(i, now[j])
        else:
            now[i] = now[j]
    return now


def test_one_stub_segment_more_renames_the_later_wires_and_rescans_nothing():
    obs, extra = _boxes(60), _boxes(3, seed=5)
    index = oi.OverlapIndex()
    index.pairs(obs)
    for step in ([*obs[:4], *extra, *obs[4:]], [*obs[:4], *obs[5:]], obs):
        now = _renamed(step)
        assert index.pairs(now) == oi.overlap_pairs(now)
    assert (index.full, index.updates) == (1, 3)


def test_two_obstacles_that_swap_places_cost_one_of_them():
    obs = _boxes(30)
    swapped = [obs[29], *obs[1:29], obs[0]]
    assert sum(k < 0 for k in oi._carried(obs, swapped)) == 2
    first_last = [*obs[1:], obs[0]]
    assert sum(k < 0 for k in oi._carried(obs, first_last)) == 1


@pytest.mark.parametrize("seed", range(3))
def test_carried_obstacles_are_equal_and_ascend_with_twins_present(seed):
    rng, obs = random.Random(seed), _boxes(25, seed)
    for _ in range(60):
        now = _edited(obs, rng)
        got = oi._carried(obs, now)
        kept = [(i, k) for i, k in enumerate(got) if k >= 0]
        assert [k for _, k in kept] == sorted({k for _, k in kept})
        assert all(obs[i].bbox == now[k].bbox for i, k in kept)
        if len(now) > 10:
            obs = now
