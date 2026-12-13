"""SR-1722: ``place_best_by_nuisance`` and the ``placer_overrides`` seam.

Build, grade and route are stubbed. What is under test is the selection
contract: candidate 0 is the untouched default, the grade floor and physical
gate run before the router, ties go to the default, and FR is the arbiter. The
routed effect is measured in ``design/router_bench/``."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from silkroute.authoring.authoring.board_verdict_first import _with_placer_overrides  # SR-3447: moved

from kicad_mcp.authoring.pcb.board_placer import BoardPlacerConfig
from kicad_mcp.authoring.recipes import place_best, place_nuisance
from kicad_mcp.authoring.recipes.place_nuisance import (
    NUISANCE,
    nuisance_members,
    place_best_by_nuisance,
)


def test_members_start_at_the_placer_default_and_are_distinct():
    ms = nuisance_members(8)
    cfg = BoardPlacerConfig()
    assert ms[0] == {k: getattr(cfg, k) for k in NUISANCE}
    assert len({tuple(sorted(m.items())) for m in ms}) == 8
    assert ms == nuisance_members(8)                   # seeded
    assert len(nuisance_members(10_000)) == 5 * 5 * 2  # capped at the grid size


def test_overrides_apply_on_top_of_the_resolved_config_not_instead_of_it():
    intent = BoardPlacerConfig(refine=True, refine_objective="intent")
    got = _with_placer_overrides(intent, {"cluster_gap_mm": 1.0})
    assert got.refine_objective == "intent" and got.refine is True   # the refine survives
    assert got.cluster_gap_mm == 1.0
    assert _with_placer_overrides(intent, None) is intent
    assert _with_placer_overrides(intent, {}) is intent
    assert _with_placer_overrides(None, {"grid_mm": 0.25}).grid_mm == 0.25
    with pytest.raises(TypeError):
        _with_placer_overrides(intent, {"no_such_knob": 1})


@pytest.fixture
def stub(monkeypatch, tmp_path):
    """Candidate i gets ``placement_mean = pm[i]``, ``unrouted = unr[i]``,
    ``m3_orient = m3[i]`` (default 1.0) and a pad short iff ``ok[i]`` is False."""
    state = SimpleNamespace(pm={}, unr={}, ok={}, m3={}, overrides=[], routed=[])

    def fake_build(spec, out_dir, *, placer_overrides=None, **kw):
        idx = int(Path(out_dir).name.rsplit("_n", 1)[1])
        state.overrides.append(placer_overrides)
        pcb = Path(out_dir) / "b.kicad_pcb"
        pcb.parent.mkdir(parents=True, exist_ok=True)
        pcb.write_text(str(idx))
        return {"files": {"pcb": str(pcb)}}

    def idx_of(pcb):
        return int(Path(pcb).read_text())

    import kicad_mcp.authoring as authoring
    monkeypatch.setattr(authoring, "build_project", fake_build)
    monkeypatch.setattr(place_nuisance, "parse_spec", lambda spec, strict: None)
    monkeypatch.setattr(place_nuisance, "score_layout_considerations",
                        lambda pcb, b, c, part: SimpleNamespace(
                            placement_mean=state.pm.get(idx_of(pcb), 0.9)))
    monkeypatch.setattr(place_nuisance, "_physical_parts",
                        lambda pcb, b, c, s: (state.m3.get(idx_of(pcb), 1.0),
                                              not state.ok.get(idx_of(pcb), True)))

    def fake_route(pcb, kw, arbiter):
        assert arbiter == "fr"                      # SR-1720: never the KRT floor
        state.routed.append(idx_of(pcb))
        n = state.unr.get(idx_of(pcb), 9)
        return -n, {"ok": True, "score": n}
    monkeypatch.setattr(place_best, "_routability_sort", fake_route)
    state.run = lambda **kw: place_best_by_nuisance(
        {}, [], None, out_dir=tmp_path, project_name="p", k=4, **kw)
    return state


def test_candidate_zero_is_the_untouched_default_build(stub):
    sel = stub.run()
    assert stub.overrides[0] is None                 # no overrides at all
    assert all(o for o in stub.overrides[1:])        # every other one is a variant
    assert len(sel.candidates) == 4 * 2 - 0          # k members x 2 pack orders
    assert sel.candidates[1].member == nuisance_members(1)[0]
    assert sel.candidates[1].pack_order == "power_flow"


def test_adopts_a_strictly_better_route_within_the_floor(stub):
    stub.pm = {0: 0.90, 3: 0.885, 5: 0.95}
    stub.unr = {0: 8, 3: 4, 5: 4}
    sel = stub.run()
    assert sel.adopted and sel.chosen == 5           # tie on unrouted -> higher grade


def test_grade_floor_and_physical_gate_run_before_the_router(stub):
    stub.pm = {0: 0.90, 2: 0.87}                     # 0.87 < 0.90 - 0.02
    stub.ok = {4: False}
    stub.unr = {0: 8, 2: 1, 4: 1}
    sel = stub.run()
    assert 2 not in stub.routed and 4 not in stub.routed
    assert "floor" in sel.candidates[2].dropped
    assert "pad short" in sel.candidates[4].dropped
    assert not sel.adopted and sel.chosen == 0


def test_physical_gate_is_relative_when_the_default_is_below_the_floor(stub):
    """tps59124, measured: EVERY candidate, the default included, is under
    place_best's m3 floor. An absolute gate adopted the default by forfeit. A
    candidate as good as the default must compete; a worse one must not."""
    floor = place_best._M3_BROKEN_FLOOR
    stub.m3 = dict.fromkeys(range(8), floor - 0.2)
    stub.m3[3] = floor - 0.3                          # physically worse than the default
    stub.unr = {0: 8, 3: 1, 6: 4}
    sel = stub.run()
    assert 3 not in stub.routed and "m3_orient" in sel.candidates[3].dropped
    assert sel.adopted and sel.chosen == 6


def test_a_tie_keeps_the_default(stub):
    stub.unr = dict.fromkeys(range(8), 6)
    sel = stub.run()
    assert not sel.adopted and sel.pcb == sel.candidates[0].pcb
    assert "strictly better" in sel.reason


def test_no_fr_verdict_returns_the_default_with_a_reason(stub, monkeypatch):
    monkeypatch.setattr(place_best, "_routability_sort",
                        lambda pcb, kw, a: (float("-inf"), {"ok": False, "reason": "no jar"}))
    sel = stub.run()
    assert not sel.adopted and sel.chosen == 0 and "no jar" in sel.reason


def test_mcp_place_by_rules_nuisance_k_builds_real_variants(tmp_path, monkeypatch):
    """The TOOL seam, with real builds on lmr33630. Only the FR probe is stubbed.
    ``placer_overrides`` must reach the placer (the variants differ) and the tool
    must report the census."""
    import hashlib
    import json

    from kicad_mcp import server
    spec = json.loads((Path(__file__).parent / "datasets/hand_authored_references"
                       / "lmr33630" / "spec.json").read_text())

    routed = {}

    def fake_route(pcb, kw, arbiter):
        h = hashlib.sha256(Path(pcb).read_bytes()).hexdigest()
        routed[str(pcb)] = h
        return -5, {"ok": True, "score": 5}                # all tie: the default stays
    monkeypatch.setattr(place_best, "_routability_sort", fake_route)
    out = server.place_by_rules(spec, str(tmp_path / "n"), "p", "lmr33630", nuisance_k=2)
    assert out["ok"], out.get("reason")
    assert len(out["candidates"]) == 2 * 2
    assert out["adopted"] is False and out["chosen"] == 0 and out["default_unrouted"] == 5
    assert Path(out["path"]).exists()
    shas = {c["idx"]: routed.get(str(Path(tmp_path / "n" / f"p_n{c['idx']}" / "p.kicad_pcb")))
            for c in out["candidates"] if c["unrouted"] is not None}
    assert len(set(shas.values())) >= 2, shas              # the overrides moved the board
