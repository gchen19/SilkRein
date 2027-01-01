"""SR-2209 item 1 — the frame-split guard: a pick may not SHIP a LETHAL its incumbent does not.

SR-628: a pick best in every selector frame can ship a LETHAL, because the selector
reads the candidate frame with the ink ruler OFF and the shipped sheet goes
through ship-only rungs it never sees. ``ship_lethal_guard.guard_ship`` reads the
SHIPPED sheet with the floors' oracle ruler and hands the ship to the first
incumbent that is strictly cleaner on the LETHAL kinds.

The canaries are the three picks the SR-2177 frame adoption made (issue SR-2209,
2026-10-24 comment), re-measured on 091b7cc8 with ``golden.emit_fixed`` + bare
``score_schematic``:

* bus_with_third_consumer: ``{decap_anchor, power_glyph_avoid_pierce,
  label_outward_justify}`` ships (2,0,0,1) — 2 ``inter_net_wire_overlap`` — vs
  the recorded pick's (0,0,0,3); ``{}`` ships (2,0,0,2), so ``{}`` alone cannot
  catch it;
* tps546c25: ``{port_labels, bootstrap_cap}`` ships (1,3,7,24) — 1
  ``wire_over_pin_stub`` — vs (0,2,9,11); ``{}`` ships (1,2,7,24);
* tps61235: ``{comb_planner, pin_anchor}`` ships (1,0,9,14) — 1
  ``power_glyph_on_label`` — vs the recorded ``{}``'s (0,0,9,11).
"""
from __future__ import annotations

import json

import pytest

from kicad_mcp.authoring.sch_gd import ship_lethal_guard as slg
from kicad_mcp.authoring.sch_gd.verification import golden as gh
from tests._tps56a37_assets import tps56a37_symbol  # noqa: F401  (autouse)
from tests._tps61235_assets import tps61235_symbol  # noqa: F401  (autouse)

# --- the decision rule, on a scripted oracle -----------------------------------

def _scripted(monkeypatch, lethal_of):
    """``shipped_lethal_kinds`` reads ``res`` as a combo key; ``ship`` records calls."""
    monkeypatch.setattr(slg, "shipped_lethal_kinds",
                        lambda spec, res, circuit=None: lethal_of[res])
    monkeypatch.setattr("kicad_mcp.authoring.pcb.spec_parse.parse_spec",
                        lambda spec, strict=False: None)
    calls = []

    def ship(c):
        k = "+".join(sorted(c)) or "{}"
        calls.append(k)
        return k
    return calls, ship


def test_a_lethal_clean_pick_ships_and_no_incumbent_is_built(monkeypatch):
    calls, ship = _scripted(monkeypatch, {"x": {}})
    assert slg.guard_ship({}, {"x": True}, "x", incumbents=({"y": True}, {}),
                          ship=ship) == ({"x": True}, "x")
    assert calls == []


def test_an_unmeasurable_pick_ships(monkeypatch):
    calls, ship = _scripted(monkeypatch, {"x": None})
    assert slg.guard_ship({}, {"x": True}, "x", incumbents=({},), ship=ship)[0] == {"x": True}
    assert calls == []


def test_the_first_strictly_cleaner_incumbent_ships(monkeypatch):
    calls, ship = _scripted(monkeypatch, {
        "x": {"inter_net_wire_overlap": 2},
        "y": {},                                   # the incumbent: clean
        "{}": {"inter_net_wire_overlap": 2}})      # the unselected build: a tie
    assert slg.guard_ship({}, {"x": True}, "x", incumbents=({"y": True}, {}),
                          ship=ship) == ({"y": True}, "y")
    assert calls == ["y"]


def test_a_tie_with_empty_is_not_a_repair(monkeypatch):
    """bus_with_third_consumer's shape: ``{}`` ships the same two LETHALs."""
    _calls, ship = _scripted(monkeypatch, {"x": {"inter_net_wire_overlap": 2},
                                           "{}": {"inter_net_wire_overlap": 2}})
    assert slg.guard_ship({}, {"x": True}, "x", incumbents=({},), ship=ship)[0] == {"x": True}


def test_a_trade_is_not_a_repair(monkeypatch):
    """lt8640's shape on main: ``{}`` clears the pick's glyph-on-label but rides
    a body edge — per-kind, that is a trade, and the pick ships."""
    _calls, ship = _scripted(monkeypatch, {"x": {"power_glyph_on_label": 1},
                                           "{}": {"wire_on_body": 1}})
    assert slg.guard_ship({}, {"x": True}, "x", incumbents=({},), ship=ship)[0] == {"x": True}


def test_the_pick_itself_and_duplicates_are_never_rebuilt(monkeypatch):
    calls, ship = _scripted(monkeypatch, {"x": {"wire_over_pin_stub": 1},
                                          "{}": {"wire_over_pin_stub": 1}})
    slg.guard_ship({}, {"x": True}, "x", incumbents=({"x": True}, {}, {}), ship=ship)
    assert calls == ["{}"]


def test_a_failing_incumbent_build_is_skipped(monkeypatch):
    _calls, _ = _scripted(monkeypatch, {"x": {"wire_over_pin_stub": 1}, "{}": {}})

    def ship(c):
        if c:
            raise RuntimeError("boom")
        return "{}"
    assert slg.guard_ship({}, {"x": True}, "x", incumbents=({"y": True}, {}),
                          ship=ship) == ({}, "{}")


def test_incumbents_are_capped(monkeypatch):
    lethal = {"x": {"wire_over_pin_stub": 1}}
    lethal.update({f"i{n}": {"wire_over_pin_stub": 1} for n in range(9)})
    calls, ship = _scripted(monkeypatch, lethal)
    slg.guard_ship({}, {"x": True}, "x",
                   incumbents=[{f"i{n}": True} for n in range(9)], ship=ship)
    assert len(calls) == slg.MAX_INCUMBENTS


# --- the wiring ----------------------------------------------------------------

def test_auto_select_levers_guards_the_shipped_build(monkeypatch):
    """The production path hands the guard the pre-rescue pick and ``{}`` as
    incumbents, the post-rescue combo as the pick, and ships what it returns."""
    from types import SimpleNamespace

    from kicad_mcp.authoring.sch_gd import registry, selection
    seen = {}
    monkeypatch.setattr(registry, "select_lever_combo_registry", lambda spec, **k: {"a": True})
    monkeypatch.setattr(registry, "rescue_levers",
                        lambda spec, combo, res, **k: ({**combo, "b": True}, res))
    monkeypatch.setattr("kicad_mcp.authoring.sch_gd.glue._run_once",
                        lambda spec, **kw: SimpleNamespace(member_body_repair_pending=0))
    monkeypatch.setattr("kicad_mcp.authoring.sch_gd.struck_label_flip.ship_label_flip",
                        lambda spec, res, diag=None: res)

    def fake_guard(spec, combo, res, *, incumbents, ship, diag=None):
        seen["combo"], seen["incumbents"] = combo, list(incumbents)
        return {}, ship({})
    monkeypatch.setattr(slg, "guard_ship", fake_guard)
    monkeypatch.setattr(selection, "auto_lever_gate_report", lambda spec: (True, "small", 3))
    res = selection._auto_select_levers({"parts": []})
    assert seen == {"combo": {"a": True, "b": True}, "incumbents": [{"a": True}, {}]}
    assert res.lever_selection["combo"] == {}


# --- the canaries, on the real fixtures ----------------------------------------

_CANARIES = {
    "bus_with_third_consumer": {"decap_anchor": True, "power_glyph_avoid_pierce": True,
                                "label_outward_justify": True},
    # Forced by hand: no selection can reach this one since SR-2842 retired the
    # bootstrap_cap lever. It is still a pick that ships a LETHAL.
    "tps546c25": {"port_labels": True, "bootstrap_cap": True},
    # Was {comb_planner, pin_anchor}, a power glyph on a label, until #914 turned the label.
    "tps61235": {"pin_anchor": True, "power_glyph_avoid_pierce": True,
                 "label_outward_justify": True},
}


def _recorded(fx):
    return json.loads((gh.GOLDEN_DIR / f"{fx}.combo.json").read_text())["combo"]


@pytest.mark.parametrize("fx", [
    "bus_with_third_consumer",
    pytest.param("tps546c25", marks=pytest.mark.slow),   # ~3 min of builds
    "tps61235",
])
def test_the_frame_split_canary_ship_is_refused(fx):
    """The forced combo ships a LETHAL the recorded pick does not: the guard
    hands the ship back to the incumbent (and ``{}`` alone would not do it on
    bus_with_third_consumer / tps546c25 — it ships the same LETHALs)."""
    spec = gh.load_spec(fx)
    rec = _recorded(fx)
    forced = _CANARIES[fx]
    from kicad_mcp.authoring.sch_gd.selection import ship_build
    from kicad_mcp.authoring.sch_gd.verification.emit_cache import cached_run_once
    pick = slg.shipped_lethal_kinds(spec, ship_build(spec, cached_run_once(spec, forced)))
    assert pick, f"{fx}: the forced canary no longer ships a LETHAL — re-measure"
    assert gh.ship_guarded_combo(spec, forced, incumbents=(rec, {})) == rec


def test_a_lethal_clean_recorded_pick_is_untouched():
    """The guard is a no-op on a pick whose shipped sheet is LETHAL-clean."""
    fx = "bus_with_third_consumer"
    rec = _recorded(fx)
    assert gh.ship_guarded_combo(gh.load_spec(fx), rec, incumbents=({},)) == rec
