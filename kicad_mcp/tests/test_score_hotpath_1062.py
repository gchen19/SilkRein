"""SR-1062 — the legibility-refine score hot path got faster without changing a value.

The orient gate's trial builds spend ~90 % of their wall in
``legibility_refine._score`` (serialize-free pool → score → cost, ~1,650 times
per tps7h4012 build). Four pure helpers on that path were rewritten for speed;
each test here pins the rewrite to the original spelling on inputs chosen to
hit its edge cases (ties, -0.0, NaN, in-place mutation, the memo bound), so a
later "simplification" cannot drift a score — and therefore an emit — silently.
The emit goldens are the end-to-end proof; these say WHICH helper broke.
"""
from __future__ import annotations

import math
import random
from itertools import product

import pytest

from kicad_mcp.authoring.sch import power_glyph_ink as pgi
from kicad_mcp.authoring.sch.boundary_score_pins import _build_pin_owning_body
from kicad_mcp.authoring.sch.obstacle_pool import Kind, Obstacle, ObstaclePool
from kicad_mcp.authoring.sch_gd.occupancy import Occupancy


def _ob(uuid, kind, anchor, bbox):
    return Obstacle(uuid=uuid, kind=kind, name="", anchor=anchor, bbox=bbox)


def _owner_reference(pool) -> dict[str, str]:
    """The pre-SR-1062 spelling, verbatim (builtin ``max``)."""
    bodies = list(pool.iter_kind(Kind.BODY))
    out: dict[str, str] = {}
    for pin in pool.iter_kind(Kind.PIN_TIP):
        px, py = pin.anchor
        best_dist: float | None = None
        best_uuid: str | None = None
        for body in bodies:
            bx0, by0, bx1, by1 = body.bbox
            dx = max(0.0, bx0 - px, px - bx1)
            dy = max(0.0, by0 - py, py - by1)
            dist = max(dx, dy)
            if best_dist is None or dist < best_dist:
                best_dist = dist
                best_uuid = body.uuid
        if best_uuid is not None and best_dist is not None and best_dist <= 12.7:
            out[pin.uuid] = best_uuid
    return out


def _random_pool(rng, *, n_bodies, n_pins, grid):
    pool = ObstaclePool()
    for i in range(n_bodies):
        x, y = rng.choice(grid), rng.choice(grid)
        w, h = rng.choice((0.0, 2.54, 5.08)), rng.choice((0.0, 2.54, 7.62))
        pool.add(_ob(f"b{i}", Kind.BODY, (x, y), (x, y, x + w, y + h)))
    for i in range(n_pins):
        pool.add(_ob(f"p{i}", Kind.PIN_TIP, (rng.choice(grid), rng.choice(grid)), (0, 0, 0, 0)))
    return pool


@pytest.mark.parametrize("seed", range(40))
def test_pin_owner_matches_the_max_spelling(seed):
    rng = random.Random(seed)
    # a coarse grid makes equidistant bodies (ties: first in pool order wins)
    # and pins exactly on a body edge (distance 0 / -0.0) common, not rare.
    grid = [-0.0, 0.0, 2.54, 5.08, 7.62, 20.32, -12.7]
    pool = _random_pool(rng, n_bodies=rng.randint(0, 9), n_pins=rng.randint(0, 25), grid=grid)
    assert _build_pin_owning_body(pool) == _owner_reference(pool)


def test_pin_owner_nan_bbox_matches_the_max_spelling():
    pool = ObstaclePool()
    pool.add(_ob("bn", Kind.BODY, (0, 0), (math.nan, 0.0, 1.0, 1.0)))
    pool.add(_ob("b1", Kind.BODY, (0, 0), (3.0, 3.0, 4.0, 4.0)))
    for i, xy in enumerate([(0.5, 0.5), (3.5, 3.5), (-2.0, 0.5), (9.0, 9.0)]):
        pool.add(_ob(f"p{i}", Kind.PIN_TIP, xy, (0, 0, 0, 0)))
    assert _build_pin_owning_body(pool) == _owner_reference(pool)


def test_iter_kind_is_the_filtered_insertion_order():
    rng = random.Random(7)
    pool = _random_pool(rng, n_bodies=12, n_pins=12, grid=[0.0, 1.0, 2.0])
    pool.remove("b3")
    pool.update(_ob("p2", Kind.PIN_TIP, (5.0, 5.0), (0, 0, 0, 0)))
    for kind in (Kind.BODY, Kind.PIN_TIP, Kind.LABEL):
        assert list(pool.iter_kind(kind)) == [
            o for o in pool.iter_obstacles() if o.kind == kind]


# --- Occupancy: the last grid walk is served only while nothing was added ----

def _walk(occ, q):
    """A fresh grid walk, bypassing the memo."""
    x0, y0, x1, y1 = q
    c = occ._CELL
    seen = set()
    for cx in range(int(min(x0, x1) // c), int(max(x0, x1) // c) + 1):
        for cy in range(int(min(y0, y1) // c), int(max(y0, y1) // c) + 1):
            seen.update(occ._grid.get((cx, cy), ()))
    return sorted(seen)


def test_occupancy_memo_sees_every_add_and_clear():
    occ = Occupancy()
    q = [0.0, 0.0, 6.0, 6.0]
    assert occ._candidate_idxs(q) == []
    occ.add((1.0, 1.0, 2.0, 2.0), kind="body", key="R1")
    assert occ._candidate_idxs(q) == [0] == _walk(occ, q)
    assert occ.count(tuple(q)) == 1
    occ.add((3.0, 3.0, 4.0, 4.0), kind="wire", net="N")
    assert occ._candidate_idxs(q) == [0, 1] == _walk(occ, q)
    # the caller mutates its query box in place: the memo must not serve the old one
    q[0] = q[2] = 50.0
    assert occ._candidate_idxs(q) == _walk(occ, q) == []
    occ.clear()
    assert occ.items == [] and occ._candidate_idxs((0.0, 0.0, 6.0, 6.0)) == []
    # clear + re-add to the SAME length must not resurrect the stale answer
    occ.add((40.0, 40.0, 41.0, 41.0), kind="body")
    occ.add((42.0, 42.0, 43.0, 43.0), kind="body")
    assert occ._candidate_idxs((0.0, 0.0, 6.0, 6.0)) == []


def test_occupancy_memo_never_changes_a_query_answer():
    rng = random.Random(11)
    occ = Occupancy()
    kinds = ("body", "power", "label", "wire", "ann", "title")
    boxes = [(rng.uniform(0, 30), rng.uniform(0, 30)) for _ in range(60)]
    for x, y in boxes:
        occ.add((x, y, x + rng.uniform(0, 6), y + rng.uniform(0, 4)),
                kind=rng.choice(kinds), net=rng.choice((None, "A", "B")),
                key=rng.choice((None, "R1", "C2")))
        q = (x - 2, y - 2, x + 3, y + 3)
        for _ in range(3):   # repeated identical queries are the memo's whole case
            fresh = Occupancy()
            for bb, n, k, kd in occ.items:
                fresh.add(bb, net=n, key=k, kind=kd)
            for kw in ({}, {"kinds": frozenset({"body"})}, {"exempt_key": "R1"},
                       {"net": "A"}):
                assert occ.count(q, **kw) == fresh.count(q, **kw)
                assert occ.cost(q, **kw) == fresh.cost(q, **kw)
                assert occ.collides(q, **kw) == fresh.collides(q, **kw)


# --- _poly_gap: memoized on the exact vertex floats -------------------------

def _square(x, y, s):
    return [(x, y), (x + s, y), (x + s, y + s), (x, y + s)]


def test_poly_gap_memo_matches_the_uncached_value():
    pgi._POLY_GAP_MEMO.clear()
    polys = [_square(x, y, s) for x, y, s in product((-0.0, 0.0, 1.27, 3.0), (0.0, 2.54),
                                                      (1.0, 2.54))]
    first = {}
    for a, b in product(polys, repeat=2):
        first[(id(a), id(b))] = pgi._poly_gap(a, b)
        assert first[(id(a), id(b))] == pgi._poly_gap_uncached(a, b)
    for a, b in product(polys, repeat=2):   # served from the memo now
        assert pgi._poly_gap(a, b) == first[(id(a), id(b))]


def test_poly_gap_memo_is_bounded(monkeypatch):
    pgi._POLY_GAP_MEMO.clear()
    monkeypatch.setattr(pgi, "_POLY_GAP_MEMO_MAX", 5)
    for i in range(20):
        pgi._poly_gap(_square(float(i), 0.0, 1.0), _square(0.0, 10.0, 1.0))
        assert len(pgi._POLY_GAP_MEMO) <= 5
    pgi._POLY_GAP_MEMO.clear()
