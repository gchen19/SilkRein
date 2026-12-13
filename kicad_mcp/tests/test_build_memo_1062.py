"""SR-1062 — the orient gate's BASELINE is served from ``build_memo``, not rebuilt.

``_gate_connection_aware_orient`` opens with ``_run_once`` under the caller's
keywords minus the lever. In a selector sweep that build already exists (the
``{}`` candidate for the orient seed, the incumbent pick for a fold candidate);
``build_memo`` remembers every PLAIN build pristine and the gate reads it back.
These tests pin the contract that makes that a pure speed-up:

* a hit removes exactly the baseline build and nothing else;
* the served build emits byte-identically and writes the same ``diag`` records
  as a rebuild;
* every hit is an independent copy (SR-896's lesson: a shared object is poisoned
  by its first serializing consumer);
* trials and the gate's own dispatch are never stored; an unkeyable or unknown
  keyword set falls back to building, never raises (a raise inside the selector's
  candidate loop reads as "candidate failed" and silently changes the pick);
* ``KICAD_MCP_SCH_GD_BUILD_MEMO=0`` restores the rebuild.
"""
from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch_gd import build_memo, glue
from kicad_mcp.authoring.sch_gd.diagnostics import Diagnostics
from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file
from kicad_mcp.authoring.sch_gd.verification.golden import load_spec

FX = "opamp_buffer"   # recorded combo carries connection_aware_orient; gate = 4 builds


@pytest.fixture(autouse=True)
def _cold_memo():
    build_memo.clear()
    yield
    build_memo.clear()


def _trace(monkeypatch, spec, **kw):
    """Run ``glue._run_once(spec, **kw)``; return (result, inner build trace) —
    each inner ``_run_once`` as its sorted ``_orient_overrides`` items."""
    orig = glue._run_once
    seen: list = []

    def counted(spec_, **k):
        ov = k.get("_orient_overrides") or {}
        seen.append(tuple(sorted(ov.items())))
        return orig(spec_, **k)

    monkeypatch.setattr(glue, "_run_once", counted)
    try:
        res = glue._run_once(spec, **kw)
    finally:
        monkeypatch.setattr(glue, "_run_once", orig)
    return res, seen[1:]          # [0] is the dispatching call itself


def _emit(res) -> str:
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "m.kicad_sch"
        serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4")
        return out.read_text()


def _records(diag):
    return [(r.component, r.subject, r.decision, r.rule, r.rationale,
             sorted(r.features), sorted(r.margins)) for r in diag.records]


def test_a_warm_memo_removes_exactly_the_baseline_build(monkeypatch):
    spec = load_spec(FX)
    _, cold = _trace(monkeypatch, spec, connection_aware_orient=True)
    assert cold[0] == (), f"the gate's first build is the baseline: {cold}"
    assert len(cold) >= 2
    # The cold gate's own baseline build stored itself; the next gate run on
    # the same keywords is served and builds everything BUT the baseline.
    assert build_memo.stats()["stores"] >= 1
    _, warm = _trace(monkeypatch, spec, connection_aware_orient=True)
    assert warm == cold[1:], f"cold {cold} -> warm {warm}"
    assert build_memo.stats()["hits"] == 1


def test_a_served_baseline_emits_and_records_like_a_rebuild():
    spec = load_spec(FX)
    d_cold, d_warm = Diagnostics(), Diagnostics()
    cold = glue._run_once(spec, connection_aware_orient=True, diag=d_cold)
    warm = glue._run_once(spec, connection_aware_orient=True, diag=d_warm)
    assert build_memo.stats()["hits"] == 1
    assert _emit(warm) == _emit(cold)
    assert _records(d_warm) == _records(d_cold)
    # The served copy itself is re-pointed at the live collector (the gate's
    # RETURN may be a trial built under a private diag, in both arms).
    d = Diagnostics()
    served = build_memo.baseline(spec, {}, d, glue._run_once)
    assert served.diag is d and build_memo.stats()["hits"] == 2


def test_a_plain_build_with_the_same_keywords_is_the_gate_s_baseline(monkeypatch):
    """The sweep's case: the ``{}`` candidate is built plain first; the orient
    seed's gate then starts from it instead of rebuilding it."""
    spec = load_spec(FX)
    plain = glue._run_once(spec)
    assert build_memo.stats() == {"hits": 0, "misses": 0, "stores": 1,
                                  "unkeyable": 0, "size": 1}
    # What the gate would be handed as its baseline IS that plain build.
    served = build_memo.baseline(spec, {}, Diagnostics(), glue._run_once)
    assert _emit(served) == _emit(plain)
    _, builds = _trace(monkeypatch, spec, connection_aware_orient=True)
    assert () not in builds, f"the baseline was rebuilt: {builds}"
    assert build_memo.stats()["hits"] == 2


def test_every_hit_is_an_independent_pristine_copy():
    spec = load_spec(FX)
    glue._run_once(spec)
    passthru = {}
    a = build_memo.baseline(spec, passthru, Diagnostics(), glue._run_once)
    a.geometry.wires.clear()                     # poison the copy we were handed
    b = build_memo.baseline(spec, passthru, Diagnostics(), glue._run_once)
    assert a is not b and b.geometry.wires, "a consumer's mutation reached the memo"
    assert build_memo.stats()["hits"] == 2


def test_trials_and_the_gate_s_own_dispatch_are_never_stored():
    """Only PLAIN builds enter the memo: after one cold gate run on a fixture
    whose proposal is rejected (baseline + full + trials), exactly ONE build —
    the baseline — was stored."""
    spec = load_spec("dual_ic_star_ground")
    glue._run_once(spec, connection_aware_orient=True)
    st = build_memo.stats()
    assert st["stores"] == 1, st
    assert st["hits"] == 0 and st["misses"] == 1


def test_unknown_or_unkeyable_keywords_fall_back_to_building_never_raise():
    calls = []

    def fake_build(spec_, **kw):
        calls.append(kw)
        return "built"

    assert build_memo.baseline({}, {"no_such_lever": True}, None, fake_build) == "built"
    assert build_memo.baseline({}, {"legibility_weights": object()}, None,
                               fake_build) == "built"
    assert len(calls) == 2 and build_memo.stats()["hits"] == 0


def test_disabled_rebuilds_the_baseline(monkeypatch):
    spec = load_spec(FX)
    glue._run_once(spec)
    monkeypatch.setattr(build_memo, "ENABLED", False)
    _, builds = _trace(monkeypatch, spec, connection_aware_orient=True)
    assert builds[0] == (), f"disabled memo must rebuild the baseline: {builds}"
    assert build_memo.stats()["hits"] == 0


def test_the_memo_is_bounded():
    spec = load_spec(FX)
    monkey = build_memo.BUILD_MEMO_MAX
    try:
        build_memo.BUILD_MEMO_MAX = 2
        for lever in ("port_labels", "decap_anchor", "host_nudge"):
            glue._run_once(spec, **{lever: True})
        assert build_memo.stats()["size"] == 2
    finally:
        build_memo.BUILD_MEMO_MAX = monkey
