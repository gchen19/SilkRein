"""SR-1865 — ``build_project`` latency: the cheap pierce count, the run counters, the
refine score budget.

* ``count_glyph_pierces`` replaced the second full ``score_pool`` that
  ``refine_glyph_pierce`` paid on every trial re-face. It is only sound if it is EXACTLY
  the ``wire_through_own_power_body`` count that ``score_pool(detect_glyph_pierce=True)``
  reports — pinned here on real pools, in every glyph orientation (each rotation of
  each glyph is a state the refine actually scores).
* ``run_stats`` counts nothing outside a ``collecting`` block, and one clean pipeline
  pass inside one.
* ``refine_for_legibility``'s ``max_scores`` budget stops the descent at a fixed score
  count, says so in ``diag``, and is the same stop every time (it counts scores, not
  seconds).
"""
from __future__ import annotations

import pytest

from kicad_mcp.authoring.sch.boundary_score import score_pool
from kicad_mcp.authoring.sch.obstacle_pool_from_geometry import build_pool_from_geometry
from kicad_mcp.authoring.sch.pair_classify import count_glyph_pierces
from kicad_mcp.authoring.sch_gd import glue, run_stats
from kicad_mcp.authoring.sch_gd.layer1_geometry import legibility_refine
from kicad_mcp.authoring.sch_gd.verification.golden import load_spec

_PIERCE = "wire_through_own_power_body"


def _scored_pierces(pool) -> int:
    sc = score_pool(pool, detect_net_merge=True, detect_wire_over_pin_stub=True,
                    detect_wire_body_lethal=True, detect_glyph_pierce=True)
    return sum(1 for v in sc.all() if v.kind.value == _PIERCE)


# Fixtures the SR-126 / item-① comments name for their pierces, plus a dense bank.
@pytest.mark.parametrize("fixture", ["four_sided_chip", "signal_bus_crossing",
                                     "i2c_bidir_ports", "mcu_quad_decoupling"])
def test_count_glyph_pierces_is_the_scorers_count(fixture):
    # The candidate frame: glyph_pierce_refine OFF, so the pierces it would clear are
    # still there to count.
    res = glue._run_once(load_spec(fixture), glyph_pierce_refine=False)
    geometry, parts, catalog = res.geometry, res.parts, res.catalog
    dpn = frozenset(res.driven_power_nets)
    states = seen_nonzero = 0
    for ps in geometry.power_symbols:
        rot0 = ps.rotation
        for rot in (0.0, 90.0, 180.0, 270.0):
            ps.rotation = rot
            snap = [(q, q.sym_at, list(q.stub), q.flag_at, list(q.flag_stub))
                    for q in geometry.power_symbols]
            pool = build_pool_from_geometry(geometry, parts, catalog,
                                            driven_power_nets=dpn)
            for q, sa, st, fa, fs in snap:      # the build relocates boxed-IC glyphs
                q.sym_at, q.stub, q.flag_at, q.flag_stub = sa, st, fa, fs
            n = count_glyph_pierces(pool)
            assert n == _scored_pierces(pool), (fixture, ps.net, rot)
            states += 1
            seen_nonzero += n > 0
        ps.rotation = rot0
    assert states > 0
    # The equality must have been tested on pierced frames, not only clean ones.
    assert seen_nonzero > 0, fixture


def test_run_stats_count_nothing_outside_a_collecting_block():
    run_stats.bump("pipeline_runs")                   # no block: a no-op, no error
    with run_stats.collecting() as stats:
        glue._run_once(load_spec("rc_lowpass"))
    assert stats["pipeline_runs"] == 1
    assert "place_reruns" not in stats and "declash_reruns" not in stats
    with run_stats.collecting() as again:
        pass
    assert again == {}


def _refine_records(diag):
    return [r for r in diag.records if r.component == "legibility_refine"]


def test_refine_score_budget_stops_the_descent_deterministically(monkeypatch):
    spec = load_spec("ams1117")              # its refine accepts a nudge (see SR-1848's pin)
    with run_stats.collecting() as free:
        res_free = glue._run_once(spec)
    assert free["legibility_refine_runs"] == 1
    used = free["legibility_refine_scores"]
    assert used > 3
    assert not any(r.decision == "budget_exhausted" for r in _refine_records(res_free.diag))

    monkeypatch.setattr(legibility_refine, "DEFAULT_MAX_SCORES", 2)
    outs = []
    for _ in range(2):
        with run_stats.collecting() as stats:
            res = glue._run_once(spec)
        outs.append((stats, [(r.decision, r.rationale) for r in _refine_records(res.diag)]))
    (stats, recs), (stats2, recs2) = outs
    assert (stats, recs) == (stats2, recs2)                 # same stop, every time
    assert stats["legibility_refine_budget_hits"] == 1
    # 2 candidate scores, then the pass-2 baseline and the final report score.
    assert stats["legibility_refine_scores"] < used
    assert ("budget_exhausted" in [d for d, _ in recs])


def test_the_default_budget_is_above_what_the_goldens_use():
    # The shipped default must bite only on outliers: the goldens' sheets are pinned
    # byte-identical by the census (SR-1865 PR), and this keeps the headroom visible.
    budget = legibility_refine.DEFAULT_MAX_SCORES
    assert budget is None or budget >= 3444 + 500    # census max + headroom
