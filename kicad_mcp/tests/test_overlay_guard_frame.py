"""SR-734 — the overlay guard's FRAME lens in ``Lever.accept``.

``_build_candidate`` builds candidates with the cosmetic last-actors OFF
(scoring neutrality), so the guard's overlay dimension is judged on a frame
that can carry TRANSIENT defects the shipped emit clears (measured on
tps65263: ``chosen+mcr`` reads overlay 0→2 on the candidate frame while the
shipped artifact carries fewer). ``Lever.accept`` therefore re-judges a
SOLE-overlay decline on the FINAL emit frame of both combos
(``_final_frame_overlay``) — the SR-126/SR-200 lens-gap machinery applied to one
guard dimension.

The contract pinned here:
  * the lens exists ONLY for levers that declare
    ``GuardPolicy(overlay_final_frame=True)`` — a default-guard lever's
    sole-overlay decline is byte-identical to the historical contract (the
    unscoped variant was measured to regress tps56a37's shipped frame via
    later composition; see GuardPolicy's docstring);
  * the re-check fires ONLY when the candidate improves its lever's metric and
    fails the guard on overlay ALONE — any other failing dimension declines
    without an emit;
  * overlay stays never-declinable in the frame it is judged on — a candidate
    whose FINAL-frame overlay rises past the incumbent's is still refused;
  * an unmeasurable final frame keeps the incumbent (``None`` ⇒ decline).

Hermetic: builds are hand-shaped tuples and ``_final_frame_overlay`` is
monkeypatched, so this costs no emits.
"""
from __future__ import annotations

from kicad_mcp.authoring.sch_gd import registry as reg
from tests.util.rebind import rebind_everywhere

# Guard that skips the wire-on family (those dims need a real serialize) but
# keeps overlay/crossing/xnet — the dimensions our fake tuples carry — and
# declares the SR-734 final-frame lens.
_GUARD = reg.GuardPolicy(wofp=False, wops=False, wtb=False, wob=False,
                         overlay_final_frame=True)


def _lever(improves=True, guard=_GUARD):
    return reg.Lever(
        name="fake", rank=99,
        trigger=lambda ctx, chosen: True,
        candidates=lambda ctx, chosen: ({"fake": True},),
        improvement=reg.Improvement("test", lambda ctx, cand, chosen: improves),
        guard=guard)


class _Ctx:
    def __init__(self):
        self.spec = {"parts": []}
        self.circuit = None
        self.ref_map = {}


def _build(combo, lex, xnet=0, overlay=0, crossing=0):
    # (combo, RunResult, honest_area, serial_lex, xnet, overlay, crossing)
    return (combo, None, 0.0, lex, xnet, overlay, crossing)


CHOSEN = _build({}, (0, 3, 44, 27), overlay=0)
CAND_OVERLAY_RISE = _build({"fake": True}, (0, 0, 50, 32), overlay=2)


def _patch_final(monkeypatch, values, calls=None):
    def fake(spec, combo):
        if calls is not None:
            calls.append(dict(combo))
        return values[frozenset(combo)]
    rebind_everywhere(monkeypatch, reg, "_final_frame_overlay", fake)


def test_sole_overlay_decline_accepts_when_final_frame_holds(monkeypatch):
    _patch_final(monkeypatch, {frozenset({"fake"}): 0, frozenset(): 0})
    assert _lever().accept(_Ctx(), CAND_OVERLAY_RISE, CHOSEN)


def test_final_frame_overlay_rise_still_declines(monkeypatch):
    """Never-declinable in the frame it is judged on: shipped 0→1 refuses."""
    _patch_final(monkeypatch, {frozenset({"fake"}): 1, frozenset(): 0})
    assert not _lever().accept(_Ctx(), CAND_OVERLAY_RISE, CHOSEN)


def test_unmeasurable_final_frame_keeps_the_incumbent(monkeypatch):
    _patch_final(monkeypatch, {frozenset({"fake"}): None, frozenset(): 0})
    assert not _lever().accept(_Ctx(), CAND_OVERLAY_RISE, CHOSEN)


def test_no_improvement_never_reaches_the_lens(monkeypatch):
    calls: list = []
    _patch_final(monkeypatch, {frozenset({"fake"}): 0, frozenset(): 0}, calls)
    assert not _lever(improves=False).accept(_Ctx(), CAND_OVERLAY_RISE, CHOSEN)
    assert calls == [], "the lens must cost nothing on a non-improving candidate"


def test_a_second_failing_dimension_declines_without_an_emit(monkeypatch):
    """Sole-overlay scope: overlay + crossing both rising ⇒ decline, no emit."""
    calls: list = []
    _patch_final(monkeypatch, {frozenset({"fake"}): 0, frozenset(): 0}, calls)
    cand = _build({"fake": True}, (0, 0, 50, 32), overlay=2, crossing=1)
    assert not _lever().accept(_Ctx(), cand, CHOSEN)
    assert calls == []


def test_lethal_or_hard_rise_declines_without_an_emit(monkeypatch):
    """Lethal/HARD are enforced inside _override_holds and stay non-declinable
    — a candidate raising HARD alongside overlay never reaches the lens."""
    calls: list = []
    _patch_final(monkeypatch, {frozenset({"fake"}): 0, frozenset(): 0}, calls)
    cand = _build({"fake": True}, (0, 4, 50, 32), overlay=2)
    assert not _lever().accept(_Ctx(), cand, CHOSEN)
    assert calls == []


def test_default_guard_never_consults_the_lens(monkeypatch):
    """A lever that does NOT declare overlay_final_frame keeps the historical
    contract exactly: sole-overlay decline, no emit paid — even when the final
    frame would have held."""
    calls: list = []
    _patch_final(monkeypatch, {frozenset({"fake"}): 0, frozenset(): 0}, calls)
    guard = reg.GuardPolicy(wofp=False, wops=False, wtb=False, wob=False)
    assert not _lever(guard=guard).accept(_Ctx(), CAND_OVERLAY_RISE, CHOSEN)
    assert calls == []


def test_the_mcr_lever_declares_the_lens():
    """The production consumers today — rank 18 (SR-734), rank 6 (SR-1956) and
    rank 16 (SR-3369)."""
    mcr = next(lv for lv in reg.LEVERS if lv.name == "multi_channel_repeat")
    assert mcr.guard.overlay_final_frame
    declared = {"multi_channel_repeat", "cap_caption_decrowd", "fb_divider"}
    others = [lv.name for lv in reg.LEVERS
              if lv.guard.overlay_final_frame and lv.name not in declared]
    assert others == [], (
        f"{others} declare the final-frame overlay lens — deliberate? Re-read "
        "the tps56a37 composition collateral in GuardPolicy's docstring first")


def _decrowd_case(monkeypatch, final):
    """The REAL ``cap_caption_decrowd`` lever on tps546c23's measured shape
    (SR-1956): the candidate lowers the caption pair (0, 2) → (0, 1), improves the
    serial lex, and its candidate frame reads overlay 1 → 2. ``final`` is the
    two FINAL-emit overlay counts ``(candidate, incumbent)``."""
    from kicad_mcp.authoring.sch_gd import selection as sel
    lever = next(lv for lv in reg.LEVERS if lv.name == "cap_caption_decrowd")
    chosen = ({}, "chosen", 285.7, (0, 0, 4, 30), 0, 1, 0)
    cand = ({"cap_caption_decrowd": True}, "cand", 245.6, (0, 0, 3, 29), 0, 2, 0)
    capt = {"chosen": (0, 2), "cand": (0, 1)}
    rebind_everywhere(monkeypatch, reg, "_serialized_caption_overlaps",
                      lambda res, circuit=None: capt[res])
    monkeypatch.setattr(sel, "_orient_override_metrics",
                        lambda res, circuit: (0, 0, 0, 0, 0))
    rebind_everywhere(monkeypatch, reg, "_netlist_preserved_or_unknown",
                      lambda res, spec: True)
    _patch_final(monkeypatch, {frozenset({"cap_caption_decrowd"}): final[0],
                               frozenset(): final[1]})
    return lever.accept(_Ctx(), cand, chosen)


def test_decrowd_survives_a_candidate_frame_only_overlay_rise(monkeypatch):
    """SR-1956: the sole-overlay decline is re-judged on the FINAL emits — both
    carry 0 on tps546c23 — so the lever is kept instead of dropped for a
    transient the shipped sheet never draws."""
    assert _decrowd_case(monkeypatch, (0, 0))


def test_decrowd_still_declines_a_shipped_overlay_rise(monkeypatch):
    assert not _decrowd_case(monkeypatch, (1, 0))


def test_guard_holding_never_reaches_the_lens(monkeypatch):
    calls: list = []
    _patch_final(monkeypatch, {frozenset({"fake"}): 0, frozenset(): 0}, calls)
    cand = _build({"fake": True}, (0, 0, 50, 32), overlay=0)
    assert _lever().accept(_Ctx(), cand, CHOSEN)
    assert calls == [], "a clean accept must not pay for an emit"
