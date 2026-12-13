"""SR-997 — the selection accept machinery must not trade a SHORT for anything.

Two measured leak mechanisms (probed on the SR-247 flip branch, where three
fixtures landed on the hole; see the issue and PR for the fold logs):

* ``bus_with_third_consumer`` — the absolute-floor family SUM flattens the
  short subfamily (overlay + crossing) and the wire-on quartet into one
  scalar, so the fold's 2-overlay pick TIED the floor rescue's 2-wofp orient
  closure and the tie kept the sheet that reads as shorted. Fixed by the
  rescue's SHIP-frame tie-break (``_ship_shorts_cleaner``): a closure strictly
  cleaner per-kind on the short family in the FINAL emit frame displaces the
  incumbent. (A candidate-frame shorts-first ``_family`` split was tried and
  REVERTED — it regressed lm2662, because the candidate frame's short counts
  diverge from the shipped sheet's.)
* ``bq25622_charger`` — every candidate-frame measurement of the pick is
  clean, but the FINAL ship frame (relocate_crossing_stubs / center / pierce
  refine applied) carries a ``net_merge`` the default ``{}`` ship frame does
  not. No per-step guard can see that class. Fixed by the whole-pick floor:
  ``_pick_raises_shorts`` compares the pick's final-frame short counts
  ``(net_merge, overlay, crossing, wire_over_pin_stub)`` per-kind against the
  default build's, and the selector falls back to ``{}`` on any raise.

Hermetic (the test_overlay_guard_frame pattern): lenses are monkeypatched, so
this costs no emits.
"""
from __future__ import annotations

from kicad_mcp.authoring.sch_gd import registry as reg
from tests.util.rebind import rebind_everywhere


class _Ctx:
    def __init__(self):
        self.spec = {"parts": []}
        self.circuit = None
        self.ref_map = {}


# --- the floor rescue's SHIP-frame shorts tie-break --------------------------

def _patch_shorts(monkeypatch, values):
    rebind_everywhere(monkeypatch, reg, "_final_frame_shorts",
        lambda spec, combo: values[frozenset(combo or {})])


def test_shorts_cleaner_closure_displaces_the_incumbent(monkeypatch):
    """THE bus_with_third_consumer tie: 2 SHIPPED overlay shorts vs 0 — the
    scalar family scores the closures equal (2 wofp on the other side), so the
    ship-frame clause must break the tie toward the short-free sheet."""
    _patch_shorts(monkeypatch, {frozenset({"orient"}): (0, 0, 0, 0),
                                frozenset({"decap"}): (0, 2, 0, 0)})
    assert reg._ship_shorts_cleaner({}, {"orient": True}, {"decap": True})


def test_a_short_kind_trade_is_not_cleaner(monkeypatch):
    """Per-kind: clearing 2 overlaps by adding 1 crossing is a NEW short."""
    _patch_shorts(monkeypatch, {frozenset({"a"}): (0, 0, 1, 0),
                                frozenset({"b"}): (0, 2, 0, 0)})
    assert not reg._ship_shorts_cleaner({}, {"a": True}, {"b": True})


def test_equal_ship_shorts_keep_the_incumbent(monkeypatch):
    _patch_shorts(monkeypatch, {frozenset({"a"}): (0, 1, 0, 0),
                                frozenset({"b"}): (0, 1, 0, 0)})
    assert not reg._ship_shorts_cleaner({}, {"a": True}, {"b": True})


def test_unmeasurable_closure_keeps_the_incumbent(monkeypatch):
    _patch_shorts(monkeypatch, {frozenset({"a"}): None,
                                frozenset({"b"}): (0, 2, 0, 0)})
    assert not reg._ship_shorts_cleaner({}, {"a": True}, {"b": True})


# --- the whole-pick ship-frame floor -----------------------------------------

def test_pick_manufacturing_a_net_merge_falls_back(monkeypatch):
    """The bq25622_charger class: candidate frames clean, ship frame merges."""
    _patch_shorts(monkeypatch, {frozenset({"stat_fanout", "port_labels"}): (1, 0, 0, 0),
                                frozenset(): (0, 0, 0, 0)})
    assert reg._pick_raises_shorts({}, {"stat_fanout": True, "port_labels": True})


def test_trading_one_short_kind_for_another_still_falls_back(monkeypatch):
    """Per-kind, not summed: 2 overlaps -> 1 crossing is a NEW short."""
    _patch_shorts(monkeypatch, {frozenset({"x"}): (0, 0, 1, 0),
                                frozenset(): (0, 2, 0, 0)})
    assert reg._pick_raises_shorts({}, {"x": True})


def test_pre_existing_shorts_shared_with_default_keep_the_pick(monkeypatch):
    """The bus/tps61235 parity case: the pick doesn't RAISE anything the
    default doesn't already carry — the floor must not fire (fixing the
    default's own shorts is emitter work, not selection work)."""
    _patch_shorts(monkeypatch, {frozenset({"x"}): (0, 2, 0, 0),
                                frozenset(): (0, 2, 0, 0)})
    assert not reg._pick_raises_shorts({}, {"x": True})


def test_pick_clearing_shorts_keeps_the_pick(monkeypatch):
    _patch_shorts(monkeypatch, {frozenset({"x"}): (0, 0, 0, 0),
                                frozenset(): (1, 2, 0, 0)})
    assert not reg._pick_raises_shorts({}, {"x": True})


def test_unmeasurable_side_skips_the_floor(monkeypatch):
    """Blind-oracle posture (SR-770's ``is not False``): a harness error must
    not flip picks corpus-wide."""
    _patch_shorts(monkeypatch, {frozenset({"x"}): None,
                                frozenset(): (0, 0, 0, 0)})
    assert not reg._pick_raises_shorts({}, {"x": True})
    _patch_shorts(monkeypatch, {frozenset({"x"}): (9, 9, 9, 9),
                                frozenset(): None})
    assert not reg._pick_raises_shorts({}, {"x": True})


def test_overlay_lens_shares_the_shorts_measure(monkeypatch):
    """SR-734's sole-overlay lens is the [1] slot of the same measurement — one
    score pass, one cache, one definition of the family."""
    _patch_shorts(monkeypatch, {frozenset({"x"}): (0, 3, 1, 0)})
    assert reg._final_frame_overlay({}, {"x": True}) == 3
    _patch_shorts(monkeypatch, {frozenset({"x"}): None})
    assert reg._final_frame_overlay({}, {"x": True}) is None
