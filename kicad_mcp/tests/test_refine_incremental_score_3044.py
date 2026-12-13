"""SR-3044 — the legibility refine no longer rebuilds and re-scores the whole pool per
score, and no answer it gives moves.

Measured on main 6b620e251: the refine is 94 % of adp5052's recorded-combo build and
91 % of ltm4644's. Half of a score was the pool build, a quarter the scorer's pair scan,
an eighth the cost's own two grids. Four reuses, each exact:

* ``OverlapIndex`` — the frame's overlapping bbox pairs, carried between frames and
  shared by ``score_pool`` and ``area_weighted_legibility_cost``;
* ``PartRegistryCache.register`` — power glyphs, wires, labels, no-connects and frame
  boxes, as the part symbols already were;
* ``ScoreInputMemo`` — a frame the descent already scored, before it is built;
* ``part_pin_tips`` — the world pin tips of an unmoved part.

Every test here compares a reuse with the from-scratch answer.
"""
from __future__ import annotations

import copy
import json
import random
from dataclasses import fields, replace
from types import SimpleNamespace

import pytest

from kicad_mcp.authoring.sch import obstacle_pool_from_geometry as opg
from kicad_mcp.authoring.sch import overlap_index as oi
from kicad_mcp.authoring.sch.bbox_touch import overlap_area
from kicad_mcp.authoring.sch.boundary_score_pool import score_pool
from kicad_mcp.authoring.sch.geometry import part_pin_tips, pin_world_position
from kicad_mcp.authoring.sch.obstacle_pool import Kind, Obstacle
from kicad_mcp.authoring.sch.pair_classify import PairContext, classify_pair, has_classifier
from kicad_mcp.authoring.sch.score_cache import ScoreCache
from kicad_mcp.authoring.sch_gd.glue import _run_once
from kicad_mcp.authoring.sch_gd.ir import LabelGlyph, PowerSym, WireSeg
from kicad_mcp.authoring.sch_gd.layer0_invariants.legibility import (
    LegibilityWeights,
    area_weighted_legibility_cost,
)
from kicad_mcp.authoring.sch_gd.layer1_geometry import legibility_refine as lr
from kicad_mcp.authoring.sch_gd.layer1_geometry import refine_input_memo as rim
from kicad_mcp.authoring.sch_gd.verification import golden

#: two small fixtures whose refine scores > 60 frames and accepts / refuses nudges
FIXTURES = ("crystal_rotated", "bq25622_charger")


def _emit(fx: str) -> str:
    """The sheet of ``fx``'s recorded combo from a build of its own: ``emit_fixed``
    would serve a build another test of this process already cached, and no refine
    would run."""
    combo = json.loads(golden._combo_path(fx).read_text())["combo"]
    return golden._serialize(_run_once(golden.load_spec(fx), **combo))


# ---- the overlap index ----------------------------------------------------

def _ob(uuid: str, kind: Kind, rng: random.Random) -> Obstacle:
    x, y = rng.uniform(0, 60), rng.uniform(0, 60)
    w, h = rng.choice(((0.1, 12.0), (12.0, 0.1), (3.0, 2.0), (25.0, 25.0)))
    return Obstacle(uuid=uuid, kind=kind, name=uuid, anchor=(x, y), bbox=(x, y, x + w, y + h))


def _brute(obs) -> list:
    out = []
    for i, a in enumerate(obs):
        for j in range(i + 1, len(obs)):
            area = overlap_area(a.bbox, obs[j].bbox)
            if area > 0.0:
                out.append((i, j, area, has_classifier(a.kind, obs[j].kind)))
    return out


@pytest.mark.parametrize("seed", range(4))
def test_the_carried_over_pairs_are_the_full_scans_pairs(seed):
    """Random walks over the moves a descent makes (move a few, append, drop) and
    some it never does (reorder, replace most, change a kind)."""
    rng = random.Random(seed)
    kinds = list(Kind)
    obs = [_ob(f"o{i}", rng.choice(kinds), rng) for i in range(70)]
    index, serial = oi.OverlapIndex(), 1000
    for step in range(120):
        assert index.pairs(obs) == _brute(obs) == oi.overlap_pairs(obs), step
        obs = list(obs)
        roll = rng.random()
        if roll < 0.55:
            for i in rng.sample(range(len(obs)), rng.randint(1, 4)):
                obs[i] = _ob(obs[i].uuid, obs[i].kind, rng)
        elif roll < 0.70:
            serial += 1
            obs.insert(rng.randrange(len(obs) + 1), _ob(f"n{serial}", rng.choice(kinds), rng))
        elif roll < 0.82:
            del obs[rng.randrange(len(obs))]
        elif roll < 0.88:
            i = rng.randrange(len(obs))
            obs[i] = replace(obs[i], kind=rng.choice(kinds))
        elif roll < 0.94:
            i, j = rng.sample(range(len(obs)), 2)
            obs[i], obs[j] = obs[j], obs[i]
        else:
            obs = [_ob(o.uuid, o.kind, rng) for o in obs]
    assert index.updates > 40, "the walk never took the incremental path"
    assert index.full > 1, "the walk never took the full path"


def test_an_equal_frame_of_new_objects_is_a_carry_over():
    rng = random.Random(7)
    obs = [_ob(f"o{i}", Kind.BODY, rng) for i in range(20)]
    index = oi.OverlapIndex()
    first = index.pairs(obs)
    assert index.pairs([replace(o, name="x") for o in obs]) is first
    assert (index.full, index.updates) == (1, 1)


def test_the_overlap_shadow_gate_catches_a_stale_pair(monkeypatch):
    monkeypatch.setenv("KICAD_MCP_OVERLAP_SHADOW", "1")
    rng = random.Random(3)
    obs = [_ob(f"o{i}", Kind.BODY, rng) for i in range(20)]
    index = oi.OverlapIndex()
    index.pairs(obs)
    index._pairs = [*index._pairs, (0, 1, 9.0, True)]
    with pytest.raises(AssertionError, match="OverlapIndex shadow"):
        index.pairs(list(obs))


def test_a_kind_pair_without_a_classifier_is_one_classify_pair_returns_none_for():
    rng = random.Random(1)
    ctx = PairContext(cosmetic_area_threshold_mm2=0.5)
    skipped = 0
    for ka in Kind:
        for kb in Kind:
            if not has_classifier(ka, kb):
                skipped += 1
                assert classify_pair(_ob("a", ka, rng), _ob("b", kb, rng), 1.0, ctx) is None
    assert skipped


# ---- the frames of a real descent -----------------------------------------

@pytest.fixture(scope="module")
def frames():
    """Every frame the refine of :data:`FIXTURES` scored, as ``(pool, score, cost)``,
    plus the memo / cache objects of each pass and the emitted sheets."""
    seen = SimpleNamespace(pools=[], passes=[], builds=0, scores=0, sheets={})
    mp = pytest.MonkeyPatch()
    real_build, real_finish = opg.build_pool_from_geometry, lr._RefinePass.finish
    real_frame = lr._RefinePass._score_frame

    def build(*a, **kw):
        out = real_build(*a, **kw)
        if kw.get("with_segments"):
            seen.pools.append(out[0])
        return out

    def frame(self):
        seen.builds += 1
        return real_frame(self)

    def finish(self):
        seen.passes.append(self)
        seen.scores += self.n_scores
        return real_finish(self)

    mp.setattr(opg, "build_pool_from_geometry", build)
    mp.setattr(lr._RefinePass, "_score_frame", frame)
    mp.setattr(lr._RefinePass, "finish", finish)
    try:
        for fx in FIXTURES:
            seen.sheets[fx] = _emit(fx)
    finally:
        mp.undo()
    return seen


def test_the_descent_scores_a_repeated_frame_once(frames):
    assert len(frames.passes) == len(FIXTURES)
    assert frames.scores > 150
    # 22 % of adp5052's scores repeat; these two fixtures repeat more than a tenth.
    assert frames.builds < 0.9 * frames.scores, (frames.builds, frames.scores)
    for p in frames.passes:
        assert p._input_memo.hits + p._input_memo.misses == p.n_scores


def test_the_descent_carries_its_pairs_and_its_obstacles_over(frames):
    kinds = set()
    for p in frames.passes:
        idx, cache = p._score_cache.overlaps, p._part_cache
        assert idx.full == 1 and idx.updates > 20, (idx.full, idx.updates)
        assert cache.other_hits > 5 * cache.other_misses, (cache.other_hits, cache.other_misses)
        kinds |= {k[0] for k in cache._others}
    assert kinds == {"wire", "label", "glyph", "flag", "frame", "nc"}, kinds


def test_scores_and_costs_read_off_the_shared_pairs_equal_the_full_scans(frames):
    cache, n = ScoreCache(), 0
    for pool in frames.pools[:60]:
        pairs = cache.overlaps.pairs(list(pool.iter_obstacles()))
        plain = score_pool(pool, detect_net_merge=True)
        cached = score_pool(pool, detect_net_merge=True, cache=cache)
        assert list(cached.all()) == list(plain.all())
        for w in (None, LegibilityWeights(raw_min_area_mm2=0.05),
                  LegibilityWeights(raw_min_area_mm2=0.0)):
            want = area_weighted_legibility_cost(plain, pool, w)
            got = area_weighted_legibility_cost(plain, pool, w, pairs=pairs)
            assert (got.total, got.contributors) == (want.total, want.contributors)
            n += len(want.contributors)
    assert n > 1000


def test_the_sheet_is_the_one_every_shadow_gate_recomputes(frames, monkeypatch):
    """Every reuse forced through a fresh recompute and compared, frame by frame."""
    for var in ("KICAD_MCP_SCORE_INPUT_SHADOW", "KICAD_MCP_OVERLAP_SHADOW",
                "KICAD_MCP_POOL_CACHE_SHADOW", "KICAD_MCP_SCORE_CACHE_SHADOW"):
        monkeypatch.setenv(var, "1")
    for fx in FIXTURES:
        assert _emit(fx) == frames.sheets[fx]


def test_the_sheet_is_the_one_no_reuse_gives(frames, monkeypatch):
    real_build = opg.build_pool_from_geometry

    def no_cache(*a, **kw):
        kw["part_cache"] = None
        return real_build(*a, **kw)

    monkeypatch.setattr(opg, "build_pool_from_geometry", no_cache)
    monkeypatch.setattr(rim.ScoreInputMemo, "answer",
                        lambda self, geometry, parts, compute: compute())
    monkeypatch.setattr(oi.OverlapIndex, "pairs", lambda self, obs: oi.overlap_pairs(obs))
    for fx in FIXTURES:
        assert _emit(fx) == frames.sheets[fx]


# ---- the input memo -------------------------------------------------------

GLYPH_FIELDS = [f.name for f in fields(PowerSym)]


def _geo():
    return SimpleNamespace(
        wires=[WireSeg((0.0, 0.0), (5.0, 0.0), "A")],
        labels=[LabelGlyph((0.0, 0.0), "A")],
        power_symbols=[PowerSym((1.0, 1.0), "GND", sym_at=(1.0, 3.0),
                                stub=[(1.0, 1.0), (1.0, 3.0)])],
        no_connects=[(9.0, 9.0)])


def _parts(at=(10.0, 10.0)):
    return {"C1": SimpleNamespace(at_mm=at, rotation_deg=0, mirror=None)}


@pytest.mark.parametrize("edit", [
    lambda g, p: setattr(g.wires[0], "b", (6.0, 0.0)),
    lambda g, p: g.wires.append(WireSeg((0.0, 0.0), (0.0, 5.0), "A")),
    lambda g, p: setattr(g.labels[0], "at", (1.27, 0.0)),
    lambda g, p: setattr(g.labels[0], "rotation", 90.0),
    lambda g, p: setattr(g.power_symbols[0], "at", (1.0, 2.0)),
    lambda g, p: setattr(g.power_symbols[0], "sym_at", (1.0, 4.0)),
    lambda g, p: g.power_symbols[0].stub.append((1.0, 5.0)),
    lambda g, p: g.no_connects.append((1.0, 1.0)),
    lambda g, p: p.update(_parts((11.27, 10.0))),
])
def test_anything_the_descent_moves_is_a_new_frame(edit):
    g, p, calls = _geo(), _parts(), []
    memo = rim.ScoreInputMemo()

    def compute():
        calls.append(1)
        return len(calls)

    assert [memo.answer(g, p, compute), memo.answer(g, p, compute)] == [1, 1]
    edit(g, p)
    assert memo.answer(g, p, compute) == 2


def test_a_replay_leaves_the_glyphs_where_the_build_left_them():
    g, p = _geo(), _parts()
    ps = g.power_symbols[0]
    start = {f: copy.copy(getattr(ps, f)) for f in GLYPH_FIELDS}

    def relocating():
        ps.sym_at, ps.stub, ps.rotation = (4.0, 1.0), [(1.0, 1.0), (4.0, 1.0)], 90.0
        ps.flag_at, ps.flag_stub = (4.0, -2.0), [(4.0, 1.0), (4.0, -2.0)]
        return "answer"

    memo = rim.ScoreInputMemo()
    assert memo.answer(g, p, relocating) == "answer"
    moved = copy.deepcopy(ps)
    for f, v in start.items():
        setattr(ps, f, v)
    assert memo.answer(g, p, lambda: pytest.fail("recomputed")) == "answer"
    assert ps == moved


def test_the_key_reads_every_field_of_a_power_glyph():
    """A field added to ``PowerSym`` has to enter the key and the replay."""
    (state,) = rim._glyphs(_geo().power_symbols)
    assert len(state) == len(GLYPH_FIELDS)


def test_the_input_shadow_gate_catches_an_answer_that_moved(monkeypatch):
    monkeypatch.setenv("KICAD_MCP_SCORE_INPUT_SHADOW", "1")
    g, p, memo = _geo(), _parts(), rim.ScoreInputMemo()
    memo.answer(g, p, lambda: 1)
    with pytest.raises(AssertionError, match="ScoreInputMemo shadow"):
        memo.answer(g, p, lambda: 2)


def test_the_input_memo_is_bounded_and_skips_an_unhashable_point():
    g, p, memo = _geo(), _parts(), rim.ScoreInputMemo()
    for i in range(3 * rim._MAX_ENTRIES):
        g.labels[0].at = (float(i), 0.0)
        memo.answer(g, p, lambda: 0)
    assert len(memo._entries) == rim._MAX_ENTRIES
    g.labels[0].at = [1.0, 2.0]
    assert [memo.answer(g, p, lambda: 5), memo.answer(g, p, lambda: 6)] == [5, 6]


# ---- the registration memo and the pin tips -------------------------------

def test_the_registration_shadow_gate_catches_a_key_that_misses_an_input(monkeypatch):
    monkeypatch.setenv("KICAD_MCP_POOL_CACHE_SHADOW", "1")
    cache, rng = opg.PartRegistryCache(), random.Random(2)
    ob = _ob("a", Kind.LABEL, rng)
    cache.register(p1 := opg.ObstaclePool(), ("k",), lambda: p1.add(ob))
    with pytest.raises(AssertionError, match="diverged"):
        cache.register(p2 := opg.ObstaclePool(), ("k",),
                       lambda: p2.add(replace(ob, anchor=(0.0, 0.0))))


def test_part_pin_tips_follow_the_part(frames):
    p = frames.passes[0]
    n = 0
    for part in p.parts.values():
        lib = p.lib_id_of(part)
        for moved in (part, replace(part, at_mm=(part.at_mm[0] + 1.27, part.at_mm[1])),
                      replace(part, rotation_deg=(int(part.rotation_deg) + 90) % 360)):
            want = [(pad, pin_world_position(moved, pad, p.catalog))
                    for pad in p.catalog.pin_numbers(lib)]
            for _ in range(2):
                assert list(part_pin_tips(moved, lib, p.catalog)) == want
            n += len(want)
    assert n > 30
