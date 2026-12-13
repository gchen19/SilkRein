"""SR-308 — routability-aware candidate selection in ``place_best_by_*``.

PR SR-297 measured the failure these tests pin: a +0.22 intent-score lever
(``strip_unreliable_side_hints``) deterministically REGRESSES FR routability
(tps546c23 7→8, tps59124 8→14 unrouted, ×3 interleaved) — intent score alone
mis-ranks candidates. ``select_by_routability`` doubles the candidate set to
{seeds} × {strip off, on} and selects lexicographically: physical
acceptability, then KRT routability (lower = better), then intent score.

These tests are HERMETIC — build/scorer/oracle are faked — because what SR-308
adds is the *selection algebra*, and the live oracle + placer paths carry
their own coverage (``test_placement_routability_oracle``, the placement
battery). The FR ground-truth validation is slice 2's measured A/B, not a
unit test.
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

import kicad_mcp.authoring as authoring
import kicad_mcp.authoring.pcb.routability_oracle as oracle_mod
import kicad_mcp.authoring.recipes.place_best as pb

# Tiny parseable spec (parse_spec is the only real call left in the loop).
_SPEC = {
    "parts": [
        {"ref": "U1", "value": "reg", "footprint": "SOIC-8"},
        {"ref": "C1", "value": "10u", "footprint": "0805"},
    ],
    "nets": [
        {"name": "VIN", "nodes": [["U1", "1"], ["C1", "1"]]},
        {"name": "GND", "nodes": [["U1", "8"], ["C1", "2"]]},
    ],
}


def _fake_build(monkeypatch, calls):
    """build_project stub: records kwargs, emits a stub pcb whose filename
    carries the arm tag (the oracle/scorer fakes key off it)."""
    def fake_build_project(spec, out_dir, **kw):
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        pcb = out_dir / f"{out_dir.name}.kicad_pcb"
        pcb.write_text("(kicad_pcb)")
        calls.append({"out_dir": out_dir.name, **kw})
        return {"files": {"pcb": str(pcb)}}
    monkeypatch.setattr(authoring, "build_project", fake_build_project)


def _arm(pcb) -> str:
    name = Path(pcb).parent.name
    return "strip" if name.endswith("_strip") else "keep"


def _seed(pcb) -> int:
    name = Path(pcb).parent.name
    return int([p for p in name.split("_") if p.startswith("s")][-1][1:])


def _fake_intent(monkeypatch, score_of):
    def fake_score(pcb, bound, circ, part=None):
        return SimpleNamespace(placement_mean=score_of(pcb), checks=[])
    monkeypatch.setattr(pb, "score_layout_considerations", fake_score)


def _fake_oracle(monkeypatch, result_of, arbiter="fr"):
    """Patch the arbiter under test — True/"fr" resolves to the FR probe,
    "krt" to the KRT oracle. The OTHER arbiter is patched to explode so a mode
    mix-up can't pass silently."""
    fr, krt = "score_placement_fr_probe", "score_placement_routability"
    hot, cold = (fr, krt) if arbiter == "fr" else (krt, fr)
    monkeypatch.setattr(oracle_mod, hot, lambda pcb, **kw: result_of(pcb))

    def wrong_arbiter(pcb, **kw):
        raise AssertionError(f"{cold} called but arbiter is {arbiter!r}")
    monkeypatch.setattr(oracle_mod, cold, wrong_arbiter)


def _run(tmp_path, **kw):
    return pb.place_best_by_rules(
        _SPEC, [], bound=None, out_dir=tmp_path, project_name="t",
        part="t", n_seeds=2, **kw)


def test_default_path_untouched_and_oracle_never_called(tmp_path, monkeypatch):
    """Flag off ⇒ byte-identical shipped behaviour: one candidate per seed, no
    strip kwarg injected, NO arbiter ever called, spread keeps its 2-tuple
    shape, best is pure max placement_mean."""
    calls = []
    _fake_build(monkeypatch, calls)
    _fake_intent(monkeypatch, lambda pcb: 0.5 + 0.4 * _seed(pcb))
    for name in ("score_placement_fr_probe", "score_placement_routability"):
        def boom(pcb, _n=name, **kw):
            raise AssertionError(f"{_n} called on the default path")
        monkeypatch.setattr(oracle_mod, name, boom)

    best = _run(tmp_path)
    assert [c["out_dir"] for c in calls] == ["t_s0", "t_s1"]
    assert all("strip_unreliable_side_hints" not in c for c in calls)
    assert best.seed == 1 and best.placement_mean == pytest.approx(0.9)
    assert best.all_seed_means == [(0, 0.5), (1, 0.9)]
    assert best.strip_side_hints is None and best.routability is None


def test_routability_outranks_intent_score(tmp_path, monkeypatch):
    """The SR-297 shape: strip arm scores much higher on intent but routes worse
    (FR-probe arbiter — the True/"fr" default). Lexicographic selection must
    pick the routable (keep) arm."""
    calls = []
    _fake_build(monkeypatch, calls)
    _fake_intent(monkeypatch, lambda pcb: {"keep": 0.60, "strip": 0.83}[_arm(pcb)])
    _fake_oracle(monkeypatch, lambda pcb: {
        "ok": True, "available": True,
        "score": {"keep": 0, "strip": 12}[_arm(pcb)]})

    best = _run(tmp_path, select_by_routability=True)
    assert [c["out_dir"] for c in calls] == [
        "t_s0_keep", "t_s0_strip", "t_s1_keep", "t_s1_strip"]
    assert [c["strip_unreliable_side_hints"] for c in calls] == [
        False, True, False, True]
    assert best.strip_side_hints is False
    assert best.routability["score"] == 0
    assert best.placement_mean == pytest.approx(0.60)
    # spread carries (seed, strip, intent, krt) for every arm
    assert (0, True, 0.83, 12) in best.all_seed_means
    assert len(best.all_seed_means) == 4


def test_intent_score_breaks_routability_ties(tmp_path, monkeypatch):
    """Equally-routable arms ⇒ the score win is KEPT (the acceptance's second
    half: score decides wherever routability is neutral)."""
    _fake_build(monkeypatch, [])
    _fake_intent(monkeypatch, lambda pcb: {"keep": 0.60, "strip": 0.83}[_arm(pcb)])
    _fake_oracle(monkeypatch, lambda pcb: {"ok": True, "available": True, "score": 3})

    best = _run(tmp_path, select_by_routability=True)
    assert best.strip_side_hints is True
    assert best.placement_mean == pytest.approx(0.83)


def test_krt_mode_uses_the_krt_oracle(tmp_path, monkeypatch):
    """select_by_routability="krt" routes the arbitration through the KRT
    oracle (research/reproduction mode) — same algebra, other scorer."""
    _fake_build(monkeypatch, [])
    _fake_intent(monkeypatch, lambda pcb: {"keep": 0.60, "strip": 0.83}[_arm(pcb)])
    _fake_oracle(monkeypatch, lambda pcb: {
        "ok": True, "available": True,
        "score": {"keep": 0, "strip": 12}[_arm(pcb)]}, arbiter="krt")

    best = _run(tmp_path, select_by_routability="krt")
    assert best.strip_side_hints is False
    assert best.routability["score"] == 0


def test_krt_absent_degrades_to_intent_selection(tmp_path, monkeypatch):
    """Arbiter toolchain absent ⇒ every arm ties at -inf on the routability
    term and the intent score decides over the DOUBLED arm set — graceful,
    never raises."""
    _fake_build(monkeypatch, [])
    _fake_intent(monkeypatch, lambda pcb: {"keep": 0.60, "strip": 0.83}[_arm(pcb)])
    _fake_oracle(monkeypatch, lambda pcb: {"ok": False, "available": False})

    best = _run(tmp_path, select_by_routability=True)
    assert best.strip_side_hints is True          # intent decides
    assert best.placement_mean == pytest.approx(0.83)
    assert best.routability == {"ok": False, "available": False}
    assert all(entry[3] is None for entry in best.all_seed_means)


def test_unscorable_candidate_sinks_below_scored_ones(tmp_path, monkeypatch):
    """KRT present but ONE arm fails to score (broken candidate) ⇒ that arm
    sorts below every scored arm regardless of its intent score."""
    _fake_build(monkeypatch, [])
    _fake_intent(monkeypatch, lambda pcb: {"keep": 0.60, "strip": 0.83}[_arm(pcb)])
    _fake_oracle(monkeypatch, lambda pcb: (
        {"ok": True, "available": True, "score": 7} if _arm(pcb) == "keep"
        else {"ok": False, "available": True, "reason": "parse"}))

    best = _run(tmp_path, select_by_routability=True)
    assert best.strip_side_hints is False
    assert best.routability["score"] == 7


def test_tie_breaks_toward_keep_arm(tmp_path, monkeypatch):
    """Identical routability AND identical intent ⇒ the earlier (strip=False,
    main-default) arm wins — the strip arm must win OUTRIGHT to ship."""
    _fake_build(monkeypatch, [])
    _fake_intent(monkeypatch, lambda pcb: 0.7)
    _fake_oracle(monkeypatch, lambda pcb: {"ok": True, "available": True, "score": 1})

    best = _run(tmp_path, select_by_routability=True)
    assert best.strip_side_hints is False and best.seed == 0


def test_topology_search_gains_the_same_arms(tmp_path, monkeypatch):
    """place_best_by_topology grows the same {strip off,on} arms and key; with
    no inductor the topology axes collapse, so arms are exactly 2×seeds and the
    spread entries are (cluster, side, seed, strip, score, krt)."""
    calls = []
    _fake_build(monkeypatch, calls)
    _fake_oracle(monkeypatch, lambda pcb: {
        "ok": True, "available": True,
        "score": {"keep": 0, "strip": 9}[_arm(pcb)]})

    def fake_intent_score(pcb, bound, circ, part=None):
        return SimpleNamespace(
            placement_score={"keep": 0.60, "strip": 0.83}[_arm(pcb)], checks=[])
    import kicad_mcp.authoring.recipes.datasheet_intent as di
    monkeypatch.setattr(di, "score_datasheet_intent", fake_intent_score)

    bound = SimpleNamespace(recipe=SimpleNamespace(layout_considerations=None))
    best = pb.place_best_by_topology(
        _SPEC, [{"companions": []}], bound, out_dir=tmp_path, project_name="t",
        part="t", n_seeds=2, select_by_routability=True)
    assert [c["out_dir"] for c in calls] == [
        "t_c0_nat_s0_keep", "t_c0_nat_s0_strip",
        "t_c0_nat_s1_keep", "t_c0_nat_s1_strip"]
    assert best.strip_side_hints is False           # routability outranks score
    assert best.placement_mean == pytest.approx(0.60)
    assert (False, None, 0, True, 0.83, 9) in best.all_topologies
