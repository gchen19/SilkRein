"""The guard fallback's probes walk a CAPPED rescue ladder.

Since SR-2940, tps546c25's guard fallback probes the built closure
``{connection_aware_orient, pullup_column}`` second. The probe walked the SR-102
rescue ladder unmetered, and every rung's rebuild on an orient-carrying combo
runs the orient gate, so that one probe cost about 2 h (5244 s alone, 7727 s on
a loaded box). The guard then refused its result, and the selection shipped
``port_labels`` exactly as it did before SR-2940.

Pinned here, without building a sheet:
  * ``rescue_levers`` prices a rung by the combo it rebuilds, so a rung composed
    onto an orient-carrying combo costs an orient build, not 1;
  * one probe's allowance fits a plain closure's whole ladder and at most one
    orient-priced build;
  * a probe whose ladder outgrows it is unmeasured (``probe_rescue`` -> None)
    and the fallback moves on to the next closure.
"""
from __future__ import annotations

import pytest

from kicad_mcp.authoring.sch_gd import registry_rescue as RR
from kicad_mcp.authoring.sch_gd import ship_guard
from kicad_mcp.authoring.sch_gd.selection import candidate_cost_units

_N_PARTS = 23                       # tps546c25
_SPEC = {"parts": [{} for _ in range(_N_PARTS)]}
_ORIENT = "connection_aware_orient"


@pytest.fixture
def ladder(monkeypatch):
    """``rescue_levers`` with every rung eligible and none winning; records the
    rungs it actually builds."""
    import silkroute.parts.authoring.pcb.spec_parse as spec_parse

    from kicad_mcp.authoring.sch_gd.verification import legibility_floor
    kinds = {k: 1 for ks, _ in RR._LEGIBILITY_RESCUE_LADDER for k in ks}
    built = []
    monkeypatch.setattr(RR, "_RESCUE_COMBO_CACHE", {})
    monkeypatch.setattr(spec_parse, "parse_spec", lambda spec, strict=False: object())
    monkeypatch.setattr(RR, "_final_frame_legibility", lambda res, circuit: dict(kinds))
    monkeypatch.setattr(RR, "_shipped_tuple",
                        lambda combo, res, circuit: (dict(combo), res, 0.0, (0, 1, 1, 1)))
    monkeypatch.setattr(legibility_floor, "tier_lex", lambda counts: (1, 1, 1))

    def _rung(spec, chosen, cur, flag, circuit, ctx):
        built.append(flag)
        return None
    monkeypatch.setattr(RR, "_try_rescue_rung", _rung)
    return built


def _walk(combo, max_builds):
    RR._RESCUE_COMBO_CACHE.clear()      # a complete walk memoises its answer
    stats = {}
    RR.rescue_levers(_SPEC, dict(combo), object(), max_builds=max_builds, stats=stats)
    return stats


def test_a_rung_on_an_orient_combo_is_priced_as_an_orient_build(ladder):
    orient = candidate_cost_units(_N_PARTS, {_ORIENT: True})
    assert orient > 1
    stats = _walk({_ORIENT: True, "pullup_column": True}, max_builds=10**6)
    assert ladder, "no rung was eligible: the harness went vacuous"
    assert stats["rescue_builds_used"] == orient * len(ladder)


def test_a_plain_combo_still_pays_one_unit_a_rung(ladder):
    stats = _walk({"port_labels": True}, max_builds=10**6)
    orient_rungs = sum(f == _ORIENT for f in ladder)
    plain_rungs = len(ladder) - orient_rungs
    assert stats["rescue_builds_used"] == (
        plain_rungs + orient_rungs * candidate_cost_units(_N_PARTS, {_ORIENT: True}))


def test_the_allowance_fits_a_plain_ladder_but_not_two_orient_builds(ladder):
    cap = ship_guard.fallback_probe_builds(_SPEC)
    plain = _walk({"port_labels": True}, max_builds=cap)
    assert not plain["rescue_truncated"], "a plain closure's ladder must fit whole"
    ladder.clear()
    orient = _walk({_ORIENT: True}, max_builds=cap)
    assert orient["rescue_truncated"]
    assert len(ladder) == 1, f"built {ladder}: the cap should allow one orient build"


def test_a_truncated_probe_is_unmeasured(monkeypatch):
    from kicad_mcp.authoring.sch_gd.verification import emit_cache
    monkeypatch.setattr(emit_cache, "cached_run_once", lambda spec, combo: "built")
    seen = {}

    def _rescue(spec, combo, res, *, records=None, max_builds=None, stats=None, **kw):
        seen["max_builds"] = max_builds
        stats["rescue_truncated"] = combo.get(_ORIENT, False)
        return dict(combo), res
    monkeypatch.setattr(RR, "rescue_levers", _rescue)
    assert ship_guard.probe_rescue(_SPEC, {_ORIENT: True}) is None
    assert seen["max_builds"] == ship_guard.fallback_probe_builds(_SPEC)
    assert ship_guard.probe_rescue(_SPEC, {"port_labels": True}) == (
        {"port_labels": True}, "built")


def test_the_fallback_skips_an_unmeasured_probe_for_the_next(monkeypatch):
    monkeypatch.setattr(ship_guard, "SHIPPED_LEX_CACHE", {})
    monkeypatch.setattr(ship_guard, "rescued_base_lex", lambda spec, metered=False: (0, 0, 0, 0))
    monkeypatch.setattr(ship_guard, "probe_rescue",
                        lambda spec, c, metered=False: None if c.get("slow") else (dict(c), None))
    monkeypatch.setattr(ship_guard, "shipped_diag_lex", lambda spec, c, res=None: (0, 0, 0, 0))
    monkeypatch.setattr(ship_guard, "_worse_than_pick", lambda spec, chosen, c: False)
    monkeypatch.setattr(ship_guard, "guard_fires", lambda spec, c, metered=False: False)
    chosen = ({"pick": True}, None, 0.0, (0, 1, 0, 0))
    slow = ({"slow": True}, None, 0.0, (0, 0, 0, 0))
    fast = ({"fast": True}, None, 0.0, (0, 0, 1, 0))
    base = ({}, None, 0.0, (0, 0, 0, 0))
    got = ship_guard.guarded_fallback({}, chosen, [base, chosen, slow, fast], base,
                                      family=lambda t: (0, 0, 0))
    assert got is fast
