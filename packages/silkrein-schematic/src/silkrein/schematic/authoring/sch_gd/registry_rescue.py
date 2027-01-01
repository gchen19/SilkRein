"""The legibility rescue ladder: rungs, their guard, and ``rescue_levers``.

Split out of :mod:`registry` (SR-1820); re-exported there.
"""
from __future__ import annotations

from typing import Optional

from silkrein.core import build_status

from . import build_deadline
from .registry_frames import (
    _lethal_kinds_cleaner,
    _netlist_preserved,
    build_ctx_key,
)
from .selection import _override_holds, _spec_key, candidate_cost_units

# --------------------------------------------------------------------------
# SR-102 — legibility as fault handling: the fallback rescue.
#
# The L1–L5 sweep left four gated legibility levers in glue, default-OFF and
# OUT of the candidate tuples (cost + golden byte-safety): ``derake_uncross``
# (S3 — lethal wire rakes/crossings → per-pin labels), ``host_nudge`` (SR-79 —
# slide a pierced glyph's small-passive host off a routed foreign wire),
# ``power_glyph_avoid_pierce`` (S1 — pierce-aware glyph refine descent), and
# ``stack_divider_floaters`` (S2 — restack a floater divider). Production never
# engaged them: when a motif recognizer misses and the generic fallback ships a
# defect-carrying frame, nothing kicked in — the levers' wins existed only as
# floor-baseline measurement combos. ``rescue_levers`` closes that gap: called
# by ``_auto_select_levers`` AFTER the combo is selected and the SHIPPED build
# exists, it fires exactly when that build's final frame carries
# LEGIBILITY_KINDS defects, and composes the kind-matched levers onto the
# (electrically-correct) pick.
#
# Two deliberate placement choices:
#   * POST-selection, on the SHIPPED build — the selector's memoized candidate
#     builds are scored with ``glyph_pierce_refine=False`` (scoring
#     neutrality), so their frames carry phantom pierces the shipped emit
#     resolves; gating on them is the L4 frame trap. The rescue only ever
#     measures full-default ``_run_once`` builds — the artifact the user gets.
#   * NOT the SR-200 recipe (fall back to ``{}``): measured a corpus-wide no-op —
#     ``{}`` is electrically broken wherever it looks more legible. The rescue
#     keeps the pick and adds fault handling on top.
#
# Acceptance (the sweep's universal contract): the candidate's final-frame
# legibility TIER TUPLE strictly drops · the shared ``_override_holds`` guard
# (never-declinable serialized lethal/HARD + the visual-short/wire-on family)
# holds · the in-process netlist partition still equals the spec. Every ladder
# lever also carries its OWN in-glue final-frame accept/revert gate, so a lever
# that can't help reverts internally → its build serializes identically to the
# incumbent → no strict tier drop → the flag is NOT added. Fixtures whose
# shipped frame is already legibility-clean never build a candidate, and the
# recorded combo goldens / emit goldens are untouched (the rescue never feeds
# back into ``select_lever_combo_registry`` or the recorded combos).
#
# Cost: one serialize+diagnose on the already-built shipped frame per bare
# selection (the trigger), plus one full ``_run_once`` + serialize+score per
# matched rung on defect-carrying fixtures only. Memoised per spec key
# (_RESCUE_COMBO_CACHE), so repeat bare builds skip the search.
# --------------------------------------------------------------------------

# kind → lever, tried in declared order (lethal tier first). A rung is only
# attempted when its kinds are PRESENT in the current final-frame counts, so
# the cost is proportional to the defect surface.
_LEGIBILITY_RESCUE_LADDER: tuple[tuple[frozenset, str], ...] = (
    # SR-280 — cross-net power-glyph stack (visual rail-to-rail short, LETHAL; the
    # top held-out lethal class post-SR-276). The destack lever is kind-honest
    # (it never trades the stack for a different lethal) and its in-glue
    # final-frame guard reverts wholesale on no-win, so a failed attempt is
    # byte-identical and the rung simply keeps the incumbent.
    (frozenset({"inter_net_power_symbol_overlap"}), "power_glyph_destack"),
    (frozenset({"wire_over_pin_stub", "inter_net_wire_crossing"}),
     "derake_uncross"),
    (frozenset({"wire_through_own_power_body"}), "host_nudge"),
    (frozenset({"wire_through_own_power_body"}), "power_glyph_avoid_pierce"),
    # SR-325 — power_glyph_on_body (a power glyph on a FOREIGN body — reads as the rail
    # bonded to that part, LETHAL). Sibling of power_glyph_avoid_pierce: the same
    # last-actor refine_power_glyphs descent, avoid_body_overlap objective. Kind-honest
    # (never trades the body-overlap for a different lethal) and its in-glue final-frame
    # guard reverts wholesale on no-win, so a failed attempt is byte-identical.
    (frozenset({"power_glyph_on_body"}), "power_glyph_avoid_body_overlap"),
    # SR-599 — the fb_divider MOTIF (SR-401) ahead of the restack fallback below.
    # Posing the divider as a column on its FB pin is the principled fix; the
    # restack only re-stacks whatever floaters remain.
    #
    # This rung exists because the motif's own lever rung (rank 16) can NEVER
    # fire on the defect it was built for, in three independent ways: the
    # emission-path scorer has ``detect_divider_floaters=False`` so the selector's
    # lex tuple cannot contain a divider defect at all; ``_fb_divider_trigger``
    # requires ``chosen[3][0] + chosen[3][1] > 0`` while the defect is SOFT; and
    # ``_fb_divider_improves`` accepts only a strict (lethal, HARD) drop, which a
    # soft-only win cannot express. The rescue has none of those blind spots — it
    # measures the FINAL frame through ``corpus_render.diagnose`` (which DOES pass
    # ``detect_divider_floaters=True``), triggers on kind presence rather than
    # tier, and accepts any strict legibility tier-tuple drop.
    #
    # Measured when the rung landed (SR-599), shipped-combo A/B over the 8 regulator
    # carriers: 2 wins, 0 losses, 6 no-ops, tps7h4012 one of the wins at
    # (1,0,1) -> (0,0,0). The 6 no-ops are tie-keeps-incumbent and cost one build
    # each only on divider-carrying fixtures.
    #
    # tps7h4012 (SR-3133, SR-3138). Its pick has been {connection_aware_orient,
    # pin_anchor} since SR-2845. On that pick the rung dropped the tier
    # (0,0,2) -> (0,0,1) and was then declined by
    # ``_rung_draws_own_body_caption`` (R4's Value across R4), on a pose that
    # stood the column on the SS_TR and COMP rows. Since SR-3138 the motif seats
    # the pin column's two-pin parts in line on their own rows and stands the
    # column past them (``layer2_templates/fb_lane.py``); the posed sheet draws
    # no caption over its own part and the rung engages: shipped lex
    # (0,0,4,12) -> (0,0,3,7), under ink (0,1,4,13) -> (0,1,4,8).
    #
    # NOT keyed on ``wire_through_own_power_body`` even though the flag also drops
    # one on lmr33630 (1,3,0)->(1,2,0): that relief is incidental to repositioning,
    # not what the motif targets, and the ladder's contract is kind-matched rungs.
    # Recorded on SR-305 as a separate lead instead.
    (frozenset({"divider_as_floaters"}), "fb_divider"),
    (frozenset({"divider_as_floaters"}), "stack_divider_floaters"),
    # SR-325 — wire_on_body (a wire trunk riding a foreign body edge, LETHAL). The SAME
    # derake/reroute machinery as derake_uncross, applied to the edge-ride kind (which
    # the boundary scorer misses — injected into the rescue counts from
    # detect_wire_hygiene by _final_frame_legibility). Convert the riding trunk to
    # per-pin labels; netlist-preserving.
    (frozenset({"wire_on_body"}), "derake_body_ride"),
    # SR-192 S0 — outward label justify (labels hardwired justify=left draw
    # INWARD over their own pin text). Global default-ON was paused (2026-07-13:
    # whack-a-mole vendor collateral); here the rescue's gates ARE the collateral
    # guard — the two known regression carriers (dual_ldo power-placer cascade,
    # signal_chain_3block convert-path label into a body) fail the strict
    # tier-drop / _override_holds acceptance and simply keep the incumbent.
    (frozenset({"label_over_pin_text"}), "label_outward_justify"),
    # SR-985 rung 2 — label_over_label (SR-984: two DIFFERENT-net labels' texts
    # eclipsing, HARD/LETHAL in the diagnose lens — the ecc83 heater-stack
    # class). The lever re-runs the EXP-4 slide pass with a guard that can SEE
    # the eclipse win (detect_text_eclipse) and its own stub collateral
    # (detect_wire_body_lethal / detect_wire_over_pin_stub), and raises the
    # SR-992 salvage cap so a big sheet's one bad slide doesn't revert the whole
    # pass unsalvaged (tps546c25: 31 moves > the default cap of 12, so its
    # VOUT/VPULL stack shipped with the salvage never consulted). Enrolled
    # here — not as a registry Lever — because the defect is invisible to the
    # selector's emission-path lex by design (SR-984 keeps detect_text_eclipse
    # OFF there for byte-identity), the exact blind-spot shape the fb_divider
    # (SR-599) and connection_aware_orient (SR-897) rungs document above. Both
    # 2026-08-18 corpus carriers (tps546c23 ×2 + 2 revoked interior-pin
    # demotions, tps546c25 ×1 + 1) clear through this rung; acceptance is the
    # standard strict tier-drop + _override_holds + netlist floor, so a
    # fixture where the slides can't win stays byte-identical.
    (frozenset({"label_over_label"}), "label_eclipse_slides"),
    # SR-985 rung 1 — label_inside_body (a pin label's glyph landing inside its
    # OWN body outline: DB9s, transistor circles, valve envelopes place pin
    # anchors on/inside the outline, so the at-pin label cannot help it; HARD
    # in the diagnose lens when SR-984 revokes the structural demotion). The
    # lever re-anchors each such label at the outside end of a leader wire
    # walked along the pin's outward axis, as a LAST geometry actor with its
    # own per-move ship-frame gate (see glue.py — two measured creation-time
    # versions minted crossing LETHALs from routing reflow before the
    # last-actor shape held). Enrolled here on the SR-325/SR-984 terms: the kind
    # is tiered in KIND_TIER + RESCUE_KINDS but deliberately NOT in
    # LEGIBILITY_KINDS, so the ladder can see it while the floor baseline
    # stays byte-stable. Acceptance is the standard strict tier-drop +
    # _override_holds + netlist floor; a fixture where no clean leader exists
    # stays byte-identical (the lever's own per-move gate reverts, and the
    # rung's tier gate then keeps the incumbent).
    (frozenset({"label_inside_body"}), "interior_pin_labels"),
    # SR-897 — annotation_over_annotation (two captions printed on top of each
    # other, SOFT) cleared by re-orienting the parts whose captions collide.
    #
    # Exactly the fb_divider rung's justification (SR-599), on a different lever:
    # ``connection_aware_orient`` is UNREACHABLE from the registry on this
    # defect in two independent ways. ``_orient_trigger`` fires only on
    # ``overlay_short > 0`` and every opamp fixture measures overlay 0, and the
    # lever's declared ``Improvement("overlay_short ↓")`` demands a STRICT
    # overlay drop — which a fixture at overlay 0 cannot express no matter how
    # much else the re-orient fixes. So the combo goldens recorded for the
    # opamp family carry an orient the live selector can never pick again (the
    # SR-742 adjudication's "fossil"). The rescue has neither blind spot: it
    # triggers on kind PRESENCE in the shipped frame and accepts any strict
    # legibility tier-tuple drop.
    #
    # Measured on opamp_differentiator (rescue frame, {port_labels} shipped):
    # 2 annotation_over_annotation -> 0, tier (0,0,2) -> (0,0,0); ship-frame lex
    # (0,0,1,7) -> (0,0,0,6) and the render un-clips Rf's Value text from its
    # own body. The resulting post-rescue combo is byte-equal to the RECORDED
    # golden {connection_aware_orient, port_labels}, so no golden moves.
    #
    # LAST rung on purpose: an orient build is the most expensive candidate in
    # the ladder (O(N²) serialize+score — the reason it is not an
    # ``_AUTO_LEVER_CANDIDATES`` base candidate at all), so it is only ever paid
    # when every cheaper rung has already run and the sheet is still not clean.
    (frozenset({"annotation_over_annotation"}), "connection_aware_orient"),
)

# SR-897 — per-rung acceptance policy for the shared ``_override_holds`` predicate.
# Default (absent) == the historical rescue contract: lethal + HARD are guarded,
# SOFT and COSMETIC are NOT.
#
# That default is incoherent for a rung whose TARGET is a soft kind: the
# annotation_over_annotation rung could clear one soft while adding three, and
# SR-919 shipped exactly that. MEASURED on lt8640 (which does not even carry the
# kind in its shipped frame — the rung triggers on the INCUMBENT's rescue frame):
# ship-frame diag lex (0,1,0,9) -> (0,1,3,22), i.e. +3 soft +13 cosmetic, and the
# rescue accepted it because its RESCUE_KINDS tier tuple dropped. The tier tuple
# is filtered to RESCUE_KINDS, so the collateral is invisible to the gate that
# admits it — this file's recurring failure mode, one level down.
#
# So this rung — and only this rung — also has to HOLD the shipped soft and
# cosmetic tiers. Per-rung on purpose: a UNIVERSAL final-frame lens was measured
# HARMFUL in SR-217 and declined, so the policy is opt-in per lever rather than a
# global tightening.
_RESCUE_GUARD_POLICY: dict[str, dict] = {
    "connection_aware_orient": {"soft": True, "cosmetic": True},
}

# spec_key -> the post-rescue combo (== the selected combo when the rescue
# declined every rung). Parallel to _REGISTRY_COMBO_CACHE. SR-1875: a rescue run
# under a naming context (``hex_label_nets`` / ``wire_net_names``) judged a
# different sheet, so it is keyed ``(spec_key, build_ctx_key(ctx))`` instead —
# the bare spec key stays the context-free answer every existing reader expects.
# SR-1920: a pinned rescue (pin set + poses) is keyed the same way. It skipped the
# SR-1596 floor then; since SR-1927 it does not and reaches the same answer, so the
# pin key is defensive (see ``_rescue_context``).
_RESCUE_COMBO_CACHE: dict = {}

#: SR-2026 — the SR-126 ship guard's COMPLETE post-rescue answer, handed to the
#: caller that asks the same question next, so ``_auto_select_levers`` does not
#: walk the same ladder a second time (up to ~29 min per selection on
#: tps546c25). Stored IN ``_RESCUE_COMBO_CACHE`` — so every existing
#: ``.clear()`` / rebind of the memo drops it too — under a tagged key
#: ``(GUARD_HANDOFF_TAG, spec_key, sorted INPUT combo items)`` whose value is
#: ``(output combo, decision records)``.
#:
#: Why not the bare spec key: that entry answers WHATEVER combo the next caller
#: brings, and the guard rescues the pick before knowing whether it fires (a
#: fired guard ships ``{}``, whose rescue is a different question). So the
#: hand-off also keys the input combo, and is consumed only by a caller asking
#: the identical question: same input combo, a ``_rescue_context`` key equal to
#: the guard's (no pins, no naming context — the guard's build carries none),
#: unmetered and unstatted (SR-817 — a budgeted caller keeps its own metered
#: ladder). Every other caller is isolated exactly as before. The decision
#: records replay into the consumer's ``diag`` in the order its own walk would
#: have written them.
GUARD_HANDOFF_TAG = "SR-2026-guard-handoff"


class _RescueLog:
    """Tee for the rescue's own decision records: into the caller's ``diag``
    (unchanged behaviour) and, for the SR-2026 hand-off, into ``sink``."""

    def __init__(self, diag, sink):
        self.diag, self.sink = diag, sink

    def record(self, **kw):
        if self.sink is not None:
            self.sink.append(dict(kw))
        if self.diag is not None:
            self.diag.record(**kw)


def guard_handoff_key(spec, combo):
    """The SR-2026 hand-off slot for a context-free rescue of ``combo`` (``None``
    when the spec has no memo key)."""
    key = _spec_key(spec)
    if key is None:
        return None
    return (GUARD_HANDOFF_TAG, key, tuple(sorted((combo or {}).items())))


def _known_answer(spec, combo, res, key, ctx, diag, records, *, handoff_ok):
    """``(combo, res)`` when this rescue's answer is already known, else
    ``None`` and the caller walks the ladder.

    First the memo (``_RESCUE_COMBO_CACHE[key]``; a hit returns the same fresh
    ``_run_once`` it always did). Then, SR-2026, the ship guard's hand-off for
    exactly this question — only when ``handoff_ok`` (unmetered, unstatted) and
    the caller's ``_rescue_context`` key IS the guard's (the bare spec key). On
    that hit the slot becomes the ordinary bare memo entry and the walk's
    decision records replay into ``diag`` / ``records``."""
    from .glue import _run_once
    if key is None:
        return None
    out = build_deadline.recall(_RESCUE_COMBO_CACHE, key)                # #941
    if out is None and handoff_ok and key == _spec_key(spec):
        handoff = guard_handoff_key(spec, combo)
        slot = build_deadline.recall(_RESCUE_COMBO_CACHE, handoff)
        if slot is not None:
            del _RESCUE_COMBO_CACHE[handoff]
            out, recs = slot
            log = _RescueLog(diag, records)
            for r in recs:
                log.record(**r)
            build_deadline.keep(_RESCUE_COMBO_CACHE, key, out)
    if out is None:
        return None
    if out == combo:
        return combo, res
    return out, _run_once(spec, diag=diag, **out, **ctx)

#: SR-1875: exceptions a caller of ``rescue_levers`` must NEVER swallow. A rescue
#: that fails on a genuine solver/scoring problem keeps the incumbent; one that
#: fails on a TypeError/NameError is signature drift or a missing import — a BUG
#: that silently turns the whole rescue off (the SR-102 rescue never ran for any
#: ``wire_net_names`` / ``hex_label_nets`` caller until SR-1875). Re-raise these.
RESCUE_BUG_EXCEPTIONS = (TypeError, NameError)


def _final_frame_legibility(res, circuit) -> Optional[dict]:
    """Per-kind RESCUE_KINDS counts of ``res``'s FINAL serialized frame — the
    rescue's own lens (A4 + hidden placeholder pin numbers + driven power nets),
    NOT an intermediate frame (the L4 re-score lesson: a gate is only correct if it
    scores the frame its metric is measured on). ``None`` on any serialize/diagnose
    failure — the caller then skips the rescue rather than reasoning from a bad
    measurement.

    RESCUE_KINDS ⊋ LEGIBILITY_KINDS: it also carries the two SR-325 body-overlap kinds.
    ``power_glyph_on_body`` comes straight from diagnose (detect_overlay_short ON).
    ``wire_on_body`` is NEVER emitted by the boundary scorer (its 0.3 mm-inset interior
    test misses the edge-ride), so it is injected here from ``detect_wire_hygiene`` on
    the SAME serialized file — the faithful edge-ride detector its rescue rung targets."""
    import tempfile as _tf
    from pathlib import Path as _Path

    from .layer1_geometry.wire_hygiene import detect_wire_hygiene
    from .serialize import serialize_to_file
    from .verification.corpus_render import diagnose
    from .verification.legibility_floor import RESCUE_KINDS
    try:
        with _tf.TemporaryDirectory() as td:
            out = _Path(td) / "chosen.kicad_sch"
            serialize_to_file(res.geometry, res.parts, res.catalog, out,
                              paper="A4", hide_placeholder_pin_numbers=True,
                              driven_power_nets=getattr(res, "driven_power_nets",
                                                        None))
            d = diagnose(out, circuit, ink_overlaps=False)  # selection frame pinned
            won = 0
            try:
                won = getattr(detect_wire_hygiene(out), "wire_on_body", 0)
            except Exception:
                won = 0
    except Exception:
        return None
    counts: dict = {}
    for v in d.get("violations", []):
        k = v.get("kind")
        if k in RESCUE_KINDS:
            counts[k] = counts.get(k, 0) + 1
    if won and "wire_on_body" in RESCUE_KINDS:
        counts["wire_on_body"] = won
    return counts


def _shipped_tuple(combo, res, circuit):
    """A ``_build_candidate``-shaped tuple for a SHIPPED (full-default) build,
    so the rescue can route acceptance through the ONE shared
    ``_override_holds`` predicate. Honest area (slot [2]) is not consulted by
    the guard and is carried as 0.0. ``None`` when the build can't be scored
    (then the candidate is skipped, never chosen)."""
    from .layer1_geometry.wire_hygiene import wire_cross_different_net as _xnet
    from .scoring import _serialized_lex, _serialized_visual
    slex = _serialized_lex(res, circuit)
    if slex is None:
        return None
    xnet = _xnet([(w.a, w.b, w.net) for w in res.geometry.wires])
    overlay, crossing = _serialized_visual(res, circuit)
    return (combo, res, 0.0, slex, xnet, overlay, crossing)


def _try_rescue_rung(spec, chosen, cur, flag, circuit, _ctx):
    """Build + fully guard ONE ladder rung (behaviour-preserving extract from
    ``rescue_levers``' loop, SR-817). Returns the accepted ``(shipped_tuple,
    counts, tier)`` or ``None`` — build failure, unmeasurable, no strict tier
    drop, a guard decline, or a netlist change all keep the incumbent."""
    from .verification.emit_cache import cached_run_once
    from .verification.legibility_floor import tier_lex
    cand_combo = {**chosen[0], flag: True}
    build_status.doing(f"legibility rescue: trying {flag}")
    try:
        # SR-2291: the memo the SR-1596 lens reads, so the lens's build of this rung
        # is a copy instead of a second full build.
        cand_res = cached_run_once(spec, cand_combo, _ctx)
    except Exception:
        return None
    ccounts = _final_frame_legibility(cand_res, circuit)
    if ccounts is None:
        return None
    ctier = tier_lex(ccounts)
    if not ctier < cur:                    # strict tier drop, or keep incumbent
        return None
    cand = _shipped_tuple(cand_combo, cand_res, circuit)
    if cand is None:
        return None
    if not (_rescue_guard_holds(spec, cand, chosen, circuit, flag, _ctx)
            and _netlist_preserved(cand_res, spec)):
        return None
    return cand, ccounts, ctier


#: SR-3255 — the shipped-sheet lenses a rung's LETHAL / HARD tiers are re-judged
#: in when the selection frame alone declines it: the production scorer and the
#: SR-126 ship guard's diagnose lens, both on the sheet ``golden.shipped_text``
#: writes. The rung must hold (``<=``) on both tiers in EVERY lens listed.
_SHIPPED_TIER_LENSES = ("shipped_prod_lex", "shipped_diag_lex")


def _rescue_guard_holds(spec, cand, chosen, circuit, flag, ctx) -> bool:
    """The rung's ``_override_holds`` guard, with the never-declinable tiers
    judged on the sheet that SHIPS when the selection frame alone objects.

    ``_shipped_tuple`` scores both builds through ``_serialized_lex``, the
    selector's cheap legacy frame (SR-628: no ``SERIALIZE_KW``, no ship step). A
    HARD that exists only there vetoed rungs whose shipped sheet is better in
    every lens. Measured on SR-3000's branch (eea09f36f): dp83848's
    ``label_outward_justify`` rung read a ``label_inside_body`` HARD (PFB over
    R3, 0.62 mm²) the shipped sheet does not carry, so the rescue kept TXD0 /
    TXD1 struck by their own wires. Reached ONLY when every other guarded
    dimension holds — the wire-on-pin family SR-1274 closed and the soft /
    cosmetic tiers of a policy that guards them are still judged as before —
    and only context-free (a naming context builds a sheet the shipped lens
    does not, SR-1875). Each lens must hold on BOTH tiers; an unmeasurable lens
    keeps the decline, so a harness error can never admit a rung."""
    policy = _RESCUE_GUARD_POLICY.get(flag, {})
    if _override_holds(cand, chosen, circuit, **policy):
        return True
    if (ctx or {}).get("hex_label_nets") or (ctx or {}).get("wire_net_names"):
        return False
    if not _override_holds(cand, chosen, circuit, lethal=False, hard=False,
                           **policy):
        return False
    return _shipped_tiers_hold(spec, cand[0], chosen[0])


def _shipped_tiers_hold(spec, cand_combo, chosen_combo) -> bool:
    """``cand_combo``'s shipped sheet carries no more LETHALs and no more HARDs
    than ``chosen_combo``'s in every ``_SHIPPED_TIER_LENSES`` lens (SR-3255).
    ``False`` when either side is unmeasurable."""
    from . import ship_guard
    for name in _SHIPPED_TIER_LENSES:
        lens = getattr(ship_guard, name)
        c, h = lens(spec, cand_combo), lens(spec, chosen_combo)
        if c is None or h is None or c[0] > h[0] or c[1] > h[1]:
            return False
    return True


def _rung_manufactures_lethal(spec, chosen_combo, cand_combo, flag, *,
                              diag=None, naming_ctx=None) -> bool:
    """True if this ladder rung composes a ship-frame LETHAL kind the incumbent
    does not carry — the rescue side of the SR-1596 floor.

    The rescue runs AFTER the registry selector, so a floor that lives only in
    ``select_lever_combo_registry`` is not the last word on what ships — and the
    rescue carries the IDENTICAL blindness: its acceptance lens
    ``_final_frame_legibility`` scores through ``diagnose(..., ink_overlaps=
    False)``, the pinned selection frame, so ``power_glyph_on_label`` is
    invisible to it too. Measured corpus-wide for SR-1596: ``ltm4644`` and
    ``timer_555_pwm`` reach a LETHAL-free registry pick and this ladder's
    ``interior_pin_labels`` / ``label_outward_justify`` rung then composes a
    sheet that ships one — ltm4644 goes from a clean ``{}`` to
    ``(2, 2, 83, 12)``.

    PER-RUNG, not on the final result, because the ladder's contract is
    kind-matched rungs: declining the one rung that manufactures a lethal leaves
    the ladder free to keep any later rung that does not, whereas a wholesale
    revert would throw away legibility wins that were never implicated. The
    comparison is against the CURRENT incumbent, so it composes down the ladder:
    every accepted rung is per-kind no worse than the one before it.

    RUNS on a pinned build too (SR-1927). Until SR-1927 it was skipped under
    ``pinned_refs`` (37de3895, SR-1596 / PR SR-1679) on the premise that the lens —
    ``cached_run_once``, which carries no pin context — would score a different
    sheet from the pinned one. The premise was false: ``pinned_refs`` is
    observational (its only consumer is ``_pinned_report``; nothing seats a pin
    in the solver), and measured, ``_run_once`` under the recorded combo emits a
    BYTE-IDENTICAL ship-frame sheet pinned and unpinned on timer_555_pwm,
    lm2662, crystal_load_caps and current_source, for both the SR-1926 test pin
    and every part pinned off-seed at 90°. So the pin-free lens already scores
    the sheet the pinned caller ships, and the skip only let a pinned rescue keep
    a rung that manufactures a LETHAL (timer_555_pwm took
    ``label_outward_justify`` pinned vs ``interior_pin_labels`` unpinned). The
    day ``pinned_refs`` starts steering placement, this lens has to carry it —
    ``test_pinned_refs_does_not_change_the_emitted_sheet`` is the tripwire.

    SR-1875: ``naming_ctx`` (``hex_label_nets`` / ``wire_net_names``) is the other
    kind of context, and it CAN be measured: the lens builds the two sheets
    under it (memoised on it) instead of the context-free ones, so the floor
    judges the sheet this caller ships. Empty ⇒ the historical lens.
    """
    if not _lethal_kinds_cleaner(spec, chosen_combo, cand_combo,
                                 naming_ctx or None):
        return False
    if diag is not None:
        diag.record(component="legibility_rescue", subject="(sheet)",
                    decision="declined", rule="ship_frame_lethal_floor",
                    rationale=f"{flag}: the composed emit ships a LETHAL "
                              f"kind the incumbent does not")
    return True


def _rung_draws_own_body_caption(chosen_res, cand_res, flag, *, diag=None) -> bool:
    """True if this ladder rung's shipped sheet draws MORE captions over their
    own part's body than the incumbent's (SR-2574).

    A part's own body is exempt from every occupancy count by design, so the
    tier lex a rung is accepted on cannot see a Value drawn across its own
    part. Measured on ``tps61235``: the registry picks ``{}``, and the
    ``fb_divider`` rung drops the tier (0, 0, 3) -> (0, 0, 0) by standing R5
    between U1 and C2 — which leaves C2 no free Value slot, so
    ``_value_fallback`` draws ``22uF`` across C2's plates (1.29 mm²). The
    selector's own SR-2035 guard (``registry_select._legibility_not_worse``)
    already refuses that trade; the rescue runs after it and did not.

    Same measure and threshold as the corpus ratchet
    (``legibility_floor.own_body_captions``), taken on the two builds the rung
    already holds — so it is judged under the caller's context and costs two
    serializations, only for a rung every other guard has passed. PER-RUNG like
    ``_rung_manufactures_lethal``: later rungs stay free to engage. An
    unmeasurable side does not decline (blind-oracle posture)."""
    from .verification.legibility_floor import own_body_captions_of
    was, now = own_body_captions_of(chosen_res), own_body_captions_of(cand_res)
    if was is None or now is None or now <= was:
        return False
    if diag is not None:
        diag.record(component="legibility_rescue", subject="(sheet)",
                    decision="declined", rule="caption_over_own_body",
                    rationale=f"{flag}: the composed emit draws {now} caption(s) "
                              f"over their own part's body, the incumbent "
                              f"{was}")
    return True


#: #546: the rungs that must improve the sheet that SHIPS, not only the ladder's own
#: frame. ``connection_aware_orient`` is offered for a SOFT caption-on-caption defect
#: that the shipped serialization, which re-places captions, usually does not carry.
_SHIPPED_GAIN_RUNGS = frozenset({"connection_aware_orient"})
_SHIPPED_GAIN_LENSES = ("shipped_diag_lex", "shipped_ink_lex", "shipped_prod_lex")


def _rung_gains_nothing_shipped(spec, chosen_combo, cand_combo, flag, *,
                                parts=(), diag=None) -> bool:
    """True if this rung's sheet, as SHIPPED, is no better than the incumbent's in
    any shipped lens (#546) — a tie keeps the incumbent, as everywhere in the ladder.

    Measured on ``i2c_pullup_pair``: the ladder's frame prints one caption on another,
    the shipped sheet does not. The orient rung turned C1 to clear it, for a shipped
    sheet that scored the same in all three lenses, and the comb search that runs next
    started from the turned sheet and shipped a value caption against the SDA wire.
    The rung's five other carriers on the routine corpus each gain in a shipped lens.

    Only the rungs in :data:`_SHIPPED_GAIN_RUNGS`, and every rung when ``parts`` (the drawn
    refs) has a part drawn unit by unit (#1173). No rung was ever taken on such a sheet
    while the netlist reading missed the units' pins. On ``ecc83`` the first one,
    ``label_outward_justify``, won in the ladder's frame and lost in all three shipped
    lenses (diagnose (0, 0, 7) -> (0, 1, 10)): a net name across the heater's pins. Under a
    naming context the two sheets are still built without it: names do not decide whether
    turning a part pays, and the ladder's answer stays the bare build's (SR-1875). An
    unmeasurable lens does not decline."""
    if flag not in _SHIPPED_GAIN_RUNGS and not any("#u" in ref for ref in parts):
        return False
    from . import ship_guard
    for name in _SHIPPED_GAIN_LENSES:
        lens = getattr(ship_guard, name)
        was, now = lens(spec, chosen_combo), lens(spec, cand_combo)
        if was is None or now is None or now < was:
            return False
    if diag is not None:
        diag.record(component="legibility_rescue", subject="(sheet)",
                    decision="declined", rule="no_gain_on_the_shipped_sheet",
                    rationale=f"{flag}: the shipped sheet scores no better in any lens")
    return True


def _pinned_memo_key(pinned_refs) -> tuple:
    """Hashable, order-free form of a ``{ref: ((x, y), rot)}`` pin set (SR-1920),
    normalised the way ``glue_stages_place`` reads it — so a JSON-lock list
    pose and a tuple pose are the same key."""
    if not hasattr(pinned_refs, "items"):    # a bare ref collection: no poses
        return tuple(sorted(str(r) for r in pinned_refs))
    out = []
    for ref, pose in pinned_refs.items():
        try:
            (px, py), prot = pose
            norm = ((float(px), float(py)), float(prot))
        except (TypeError, ValueError):
            norm = repr(pose)            # malformed: still distinct, never shared
        out.append((str(ref), norm))
    return tuple(sorted(out))


def _rescue_context(spec, pinned_refs, hex_label_nets, wire_net_names):
    """``(naming_ctx, build_ctx, memo_key)`` for one ``rescue_levers`` call
    (SR-1875). ``build_ctx`` rides every rebuild; ``naming_ctx`` is the part of it
    the SR-1596 lens can measure. The memo is keyed on the naming context AND,
    since SR-1920, the pin set with its poses. SR-1920 needed that because a pinned
    rescue then walked the ladder WITHOUT the SR-1596 floor and reached a
    different answer; since SR-1927 the floor runs pinned too and the two answers
    agree (the sheet is byte-identical), so the pin key is now defensive only —
    it costs a pinned build one cold ladder walk and keeps the two from ever
    sharing an answer should ``pinned_refs`` start steering placement. No
    context at all ⇒ the bare spec key, exactly as before."""
    naming_ctx: dict = {}
    if hex_label_nets:
        naming_ctx["hex_label_nets"] = frozenset(hex_label_nets)
    if wire_net_names:
        naming_ctx["wire_net_names"] = True
    build_ctx = {"pinned_refs": pinned_refs} if pinned_refs else {}
    build_ctx.update(naming_ctx)
    memo_ctx = dict(naming_ctx)
    if pinned_refs:
        memo_ctx["pinned_refs"] = _pinned_memo_key(pinned_refs)
    key = _spec_key(spec)
    if key is not None and memo_ctx:
        key = (key, build_ctx_key(memo_ctx))
    return naming_ctx, build_ctx, key


def rescue_levers(spec, combo, res, *, diag=None, pinned_refs=None,
                  hex_label_nets=(), wire_net_names=False,
                  max_builds=None, stats=None, records=None):
    """The SR-102 legibility fallback rescue (see the block comment above).

    ``res`` is the SHIPPED build ``_auto_select_levers`` just produced under the
    selected ``combo``. Returns ``(final_combo, final_res)`` — unchanged unless a
    ladder lever strictly improved the final frame's legibility tier under the
    full guard stack.

    SR-720: ``pinned_refs`` is CONTEXT, not a lever, so it rides EVERY rebuild here.
    Every returned build that is not ``res`` itself comes from a fresh
    ``_run_once``, and a rebuild that dropped the pin set would return a
    ``pinned_report`` of ``{}`` — i.e. the report would silently disappear on
    exactly the designs that needed a rescue. ``None``/empty ⇒ byte-identical.

    SR-817: ``max_builds`` meters the ladder in the SAME unit as the SR-708 search
    budget — candidate BUILDS (each eligible rung costs a fresh ``_run_once``,
    the expensive step). ``None`` (every pre-existing caller) is unmetered and
    byte-identical to the historical contract. With a cap, the ladder stops
    before the build that would exceed it; ``0`` skips the ladder entirely,
    which is what makes the slice-3 design doc's "a 1-candidate budget yields
    the default build" contract actually TRUE (the rescue was the unmetered
    phase that overran every k=1 row 4-12x and was the only phase that changed
    the pick). A metered call NEVER WRITES ``_RESCUE_COMBO_CACHE`` — a
    truncated rescue served to a later unbudgeted caller is the same memo
    poisoning the registry's budget path already refuses (reading a cached
    COMPLETE rescue is fine: it costs nothing). ``stats`` (optional out-dict)
    gets ``rescue_builds_used`` / ``rescue_truncated`` so the caller can stamp
    the truncation — a truncated rescue must never read as a complete one.

    SR-1875: ``hex_label_nets`` / ``wire_net_names`` are CONTEXT exactly as
    ``pinned_refs`` is (``_auto_select_levers`` forwards all three), so they ride
    every rebuild here too — a rung judged on a sheet without the caller's names
    or chevrons is judged on a sheet the caller never receives. Before SR-1875 this
    signature lacked them, the call raised ``TypeError``, and a bare ``except``
    in the caller turned the whole rescue OFF for any caller that set either.
    A naming context also keys the memo (see ``_RESCUE_COMBO_CACHE``). Both at
    their defaults ⇒ byte-identical to the historical contract.

    SR-2026: ``records`` (optional out-list) receives this call's own decision
    records (the ``legibility_rescue`` engaged/declined entries ``diag`` gets),
    so the SR-126 ship guard can hand its answer on (see ``GUARD_HANDOFF_TAG``).
    A context-free, unmetered, unstatted call whose exact input combo the guard
    already rescued reads that answer instead of walking the ladder again —
    the same rebuild a memo hit does, plus the walk's records replayed into
    ``diag``."""
    from silkrein.parts.authoring.pcb.spec_parse import parse_spec

    from .glue import _run_once
    from .verification.legibility_floor import tier_lex

    metered = max_builds is not None
    if stats is not None:
        stats.update(rescue_builds_used=0, rescue_truncated=False)
    naming_ctx, _ctx, key = _rescue_context(spec, pinned_refs, hex_label_nets,
                                            wire_net_names)
    known = _known_answer(spec, combo, res, key, _ctx, diag, records,
                          handoff_ok=not metered and stats is None)
    if known is not None:
        return known
    if metered and max_builds <= 0:
        # Budget already spent by the search: the ladder is skipped, not run
        # thin. Reported as truncated because nothing was MEASURED — "no rung
        # engaged" and "no rung was affordable" must not read the same.
        if stats is not None:
            stats["rescue_truncated"] = True
        return combo, res

    circuit = parse_spec(spec, strict=False)
    counts = _final_frame_legibility(res, circuit)
    chosen = (None if counts is None or tier_lex(counts) == (0, 0, 0)
              else _shipped_tuple(combo, res, circuit))
    if chosen is None:
        # Tier-clean or unmeasurable — the ladder never runs, the result is
        # COMPLETE, so it caches even on a metered call.
        if key is not None and not build_deadline.cut_short():     # #619: nor a cut pick's
            build_deadline.keep(_RESCUE_COMBO_CACHE, key, combo)
        return combo, res
    cur = tier_lex(counts)

    builds_used = 0
    truncated = False
    log = (_RescueLog(diag, records)
           if diag is not None or records is not None else None)
    _n_parts = len(spec.get("parts", []) or []) if isinstance(spec, dict) else 0
    for kinds, flag in _LEGIBILITY_RESCUE_LADDER:
        if chosen[0].get(flag) or not any(counts.get(k) for k in kinds):
            continue
        # SR-816: rungs are priced like search candidates — the orient rung's
        # build is the same O(N²) emit-and-score the fold's orient candidate
        # is, so it charges the same units, not 1. A rung's rebuild carries the
        # combo it is composed onto as well, so a rung on a combo that already
        # has ``connection_aware_orient`` runs the orient gate too and is priced
        # that way: on tps546c25 each such rung measured 12-31 min, not 20 s.
        _cost = candidate_cost_units(_n_parts, {**chosen[0], flag: True})
        # #498: past the build deadline every rung is skipped the same way, unmeasured.
        if ((metered and builds_used + _cost > max_builds)
                or build_deadline.stop("legibility_rescue")):
            # SR-817: skip the rung that would exceed the allowance (a cheaper
            # rung further down may still fit — SR-816); whatever was skipped is
            # unmeasured, so report truncation.
            truncated = True
            if stats is not None:
                stats["rescue_truncated"] = True
            continue
        builds_used += _cost
        hit = _try_rescue_rung(spec, chosen, cur, flag, circuit, _ctx)
        if hit is None:
            continue
        if _rung_manufactures_lethal(spec, chosen[0], hit[0][0], flag,
                                     diag=log, naming_ctx=naming_ctx):
            continue
        if (_rung_draws_own_body_caption(chosen[1], hit[0][1], flag, diag=log)
                or _rung_gains_nothing_shipped(spec, chosen[0], hit[0][0], flag,
                                               parts=chosen[1].parts, diag=log)):
            continue
        if log is not None:
            log.record(component="legibility_rescue", subject="(sheet)",
                        decision="engaged", rule="final_frame_tier_strict_drop",
                        rationale=f"{flag}: legibility tier {cur}->{hit[2]}")
        chosen, counts, cur = hit
        if cur == (0, 0, 0):
            break

    if stats is not None:
        stats["rescue_builds_used"] = builds_used
    # SR-817: a TRUNCATED ladder's result must never be served to a later
    # unbudgeted caller (the registry's own memo rule). The early return
    # above stays cached even when metered — a tier-clean/unmeasurable result
    # is complete, the ladder never ran.
    # #498: unmetered truncation is the deadline; #619: the pick itself was cut short
    if key is not None and not truncated and not build_deadline.cut_short():
        build_deadline.keep(_RESCUE_COMBO_CACHE, key, chosen[0])
    if diag is not None and chosen[0] != combo:
        # Rebuild the engaged combo under the caller's diag so the recorded
        # decisions describe the RETURNED build (``_run_once`` is a pure
        # function of (spec, combo) — Phase 0a — so this is byte-identical).
        return chosen[0], _run_once(spec, diag=diag, **chosen[0], **_ctx)
    return chosen[0], chosen[1]
