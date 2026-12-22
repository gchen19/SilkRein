"""Serialized-artifact scoring helpers (Phase 2 decomposition).

The production scoring surface the lever-selector + the orient gate consult:
every function takes a ``RunResult`` (+ the circuit) and measures the SERIALIZED
``.kicad_sch`` the artifact actually ships — the only authoritative signal
(CLAUDE.md: the lex tuple is judged on the emitted file, not the lossy in-mem
pool). This is the Phase-4 staging ground for consolidating with
``boundary_score``.

Extracted VERBATIM from ``glue.py`` — pure relocation, no logic change. These
functions reference ZERO glue-internal symbols (they import only from
``serialize`` / ``boundary_score`` / ``wire_hygiene`` / ``obstacle_pool*`` /
``legibility``), so the module sits strictly BELOW selection in the import order
with no cycle.
"""

from __future__ import annotations

from ..sch.boundary_score import score_pool
from . import run_stats


def _honest_lex_area(res):
    """(honest lex, honest area-cost total) for a RunResult, scored on the
    in-memory ``build_pool_from_geometry`` pool — the SAME honest oracle the refine
    passes use (net labels + power glyphs + pin-NAME text that the light ``_to_pool``
    / ``res.score`` omit), with no serialize round-trip. Returns ``(None, inf)`` if
    the pool can't be built, so a bad candidate is skipped rather than chosen.

    SIDE-EFFECT-FREE w.r.t. geometry: ``build_pool_from_geometry`` (like
    ``serialize``) runs ``_joint_relocate_boxed_ics``, which mutates power symbols'
    sym_at/stub in place for a 4-side-boxed IC. Snapshot every power symbol and
    restore it after scoring, so the RunResult the selector returns carries the
    PRISTINE run_on_spec geometry (serialize re-applies the relocation itself) —
    same guard power_glyph_refine._score uses (79e4648)."""
    try:
        from ..sch.obstacle_pool_from_geometry import build_pool_from_geometry
        from .layer0_invariants.legibility import area_weighted_legibility_cost
        from .layer1_geometry.flag_riders import restore_glyphs, snap_glyphs
        snap = snap_glyphs(res.geometry)
        try:
            pool = build_pool_from_geometry(
                res.geometry, res.parts, res.catalog,
                driven_power_nets=res.driven_power_nets)
            sc = score_pool(pool, detect_net_merge=True)
            return sc.lex_tuple(), area_weighted_legibility_cost(sc, pool).total
        finally:
            restore_glyphs(snap)
    except Exception:
        return None, float("inf")


#: SR-1548 — the ink-overlap ruler in the SELECTION / in-pipeline emission frame.
#:
#: ``False`` (today) is the pinned pre-SR-1534 pricing: the selector and the gates
#: inside ``_run_once`` score with ``detect_ink_overlaps`` / ``detect_text_eclipse``
#: OFF, while the floors, the MCP tools, ``refine_region`` and ``diagnose`` price
#: them. ``True`` adopts the production ruler in the frame that CHOOSES what ships.
#:
#: One switch for all six pinned call sites (here, ``registry``, ``glue``), so the
#: adoption A/B is one flag rather than six edits that can drift apart. Flipping it
#: re-ranks candidates and moves picks — that is the measurement SR-1548 exists for,
#: and it needs the corpus sweep + per-pick adjudication + a combo/canon re-record.
SELECTOR_INK_RULER = False

#: SR-1662 — the TEXT-ECLIPSE half of that ruler, on its own flag. **OFF: the
#: "free to adopt" premise is refuted by the widened measurement.**
#:
#: SR-1548 step 2 decomposed the flip per detector over the four fixtures the full
#: flip moves and found this half moved none of them, so SR-1662 proposed adopting
#: it alone. Widened to all 101 corpus fixtures
#: (``probe_1548_flip.py --arm eclipse``) it moves exactly one pick —
#: **tps56a37**, ``{decap_anchor, label_outward_justify, pin_anchor}`` →
#: ``{decap_anchor}`` — and the two blind judges BOTH prefer the sheet that
#: ships today (``adjudicate_1548_movers.py``; the second judge sees the pair
#: mirrored, and both name the same defect on the new sheet).
#:
#: The mechanism is why this flag is not folded into the switch above: the
#: production lex calls the new sheet better (LETHAL 2 → 1) because it is read
#: with the WHOLE ruler, while the selector under this half alone still prices
#: no ink — so it trades a text eclipse for a GND triangle drawn over the VIN
#: label, which is exactly the ``power_glyph_on_label`` ink (SR-1547) it cannot
#: see. Half a ruler can move a pick INTO the other half's blind spot.
#:
#: Flip it once the ink half lands (SR-1661 → SR-1548), and re-run the arm: one
#: fixture is the whole cost, and it is already adjudicated.
SELECTOR_TEXT_ECLIPSE = False

#: SR-1367 — ``annotation_over_annotation`` (a part's Reference stacked on its
#: Value, the ``"C5"+"100nF" -> "C00nF"`` mash) in the selection lens. **OFF.**
#:
#: ``detect_annotation_stack`` is opt-in in ``score_schematic``, and this lens
#: never opted in, so the greedy fold (``_override_holds``) cannot see the kind
#: at all while the rescue ladder's ``tier_lex`` does — the two selection paths
#: disagree about whether a caption mash is visible. The issue measured the
#: veto shape (a guard dimension in ``_override_holds``) and refuted it: it
#: drops ``port_labels`` on three fixtures where the lever buys every dropped
#: port for one or two captions. This switch is the OTHER shape — the kind is
#: RANKED in the objective, not vetoed — and it ships OFF, like the SR-1662 flag,
#: because it re-ranks the fold wherever a candidate carries the kind.
#:
#: The census that decides a flip is
#: ``scripts/probe_1367_annotation_stack_census.py``; the record is
#: ``design/sch_gd_1367_annotation_stack_census_2026-09-27.md``. Default OFF
#: keeps ``selection_lens_kwargs()`` byte-identical to before (the key is not
#: even emitted), so emission is unchanged.
SELECTOR_ANNOTATION_STACK = False


def selection_lens_kwargs(*, overlay_short: bool | None = None) -> dict:
    """Detector flags for a scorer call in the selection / in-pipeline frame.

    ``overlay_short`` pins that one detector where the call site always wants it
    (the overlay/visual-short probes ask for it explicitly); left ``None`` it
    follows the switch, which is what ``_serialized_lex`` and the emit-frame gate
    do. Every other production default (the lethal family, SR-1536's overlay short
    where the site asks for it) is untouched.

    SR-1662: the text-eclipse detector follows its OWN switch, adopted on its own
    because it is measured to move no pick; the ink half still waits on SR-1661.

    SR-1367: ``detect_annotation_stack`` joins the lens ONLY when
    ``SELECTOR_ANNOTATION_STACK`` is on. Off, the key is absent (not ``False``)
    so the returned dict — and every call site that splats it — is exactly what
    it was before the switch existed. It is independent of the ink switch: the
    ink ruler does not turn it on."""
    on = bool(SELECTOR_INK_RULER)
    kw = {"detect_ink_overlaps": on,
          "detect_text_eclipse": on or bool(SELECTOR_TEXT_ECLIPSE),
          "detect_overlay_short": on if overlay_short is None else overlay_short}
    if SELECTOR_ANNOTATION_STACK:
        kw["detect_annotation_stack"] = True
    return kw


def _overlay_short_count(res, circuit) -> int:
    """Number of LETHAL overlay-shorts (power glyph on a body / foreign-net wire over a
    power GLYPH / two diff-net wires drawn collinearly — the ERC-invisible visual-short
    family) in ``res``'s serialized geometry. Used by the lever-selector's orient
    OVERRIDE to decide whether connection_aware_orient earns its O(N²) cost on a
    fixture (and whether it strictly reduces the count). Returns 0 on any failure."""
    return _orient_override_metrics(res, circuit)[0]


def _orient_override_metrics(res, circuit) -> tuple[int, int, int, int, int]:
    """``(overlay_short, wire_over_foreign_pin, wire_over_pin_stub, wire_through_body,
    wire_on_body)`` for the lever-selector's overrides — all from ONE serialize. The
    last FOUR are the exemption-free "wire visibly on a pin / through-or-on a body"
    family (wire_hygiene): they read as shorts too, so an override must not let a lever
    trade an overlay short for one of THEM (four_sided's re-orient drops overlay 4→2 but
    routes a GND wire through #PWR_GND.1 — a net-blind wire_over_foreign_pin the gold
    has 0 of; that is not a clean win, so orient is rejected there). ``wire_on_body``
    is the same scaffold-ratcheted faithful family (``test_exp_d_no_wire_on_body``,
    ceil 0) — the comb override must not select a comb whose rail rides a body. (The
    mcu top tooth used to do exactly that — its straight gnd rail rode the nRESET
    pull-up's body, keeping the comb lever-only — until the A1 re-layout gnd-anchored
    that tooth and lifted the pull-up clear; the guard stays as the general invariant.)
    Returns zeros on any serialize/score failure (a candidate that can't be measured is
    treated as no-improvement, so the override never fires on it)."""
    import tempfile as _tf
    from pathlib import Path as _Path

    from ..sch.boundary_score import ViolationKind, score_schematic
    from .layer1_geometry.wire_hygiene import detect_wire_hygiene
    from .overlay_runs import overlay_count_by_run_from_file
    from .serialize import serialize_to_file
    _OK = (ViolationKind.WIRE_OVER_POWER_GLYPH, ViolationKind.POWER_GLYPH_ON_BODY,
           ViolationKind.INTER_NET_WIRE_OVERLAP)
    try:
        with _tf.TemporaryDirectory() as td:
            out = _Path(td) / "overlay.kicad_sch"
            serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4")
            sc = score_schematic(out, spec=circuit, detect_net_merge=True,
                                 **selection_lens_kwargs(overlay_short=True))  # SR-1548
            hyg = detect_wire_hygiene(out)
            # SR-3657: one short per wire RUN across a glyph (``overlay_runs``).
            overlay = overlay_count_by_run_from_file(sc, out, _OK, sc.lethal)
        return (overlay, hyg.wire_over_foreign_pin, hyg.wire_over_pin_stub,
                hyg.wire_through_body, hyg.wire_on_body)
    except Exception:
        run_stats.bump_unmeasured("wire_family")
        return (0, 0, 0, 0, 0)


def _serialized_lex(res, circuit, *, emit_frame: bool = False):
    """Serialize ``res``'s geometry to a temp .kicad_sch and score it with the
    PRODUCTION scorer — the SAME path the scorecard's serialize stage and the
    regression ratchet use. Returns the lex tuple, or ``None`` on failure (a
    candidate that can't be scored is skipped, never chosen). This is the
    correctness signal the in-memory honest pool is blind to.

    Phase 4 (2026-06-09): the three lethal detectors — ``detect_net_merge``,
    ``detect_wire_over_pin_stub``, ``detect_wire_body_lethal`` — are now the
    CANONICAL ``score_schematic`` default, so this calls the bare entry point and
    every consumer (selector, scorecard, emit-block, inspector) shares ONE lethal
    definition (``tests/test_cross_consumer_lethal.py`` — all 17 agree). The three
    detectors' role is unchanged, just no longer opted in here:

      * WIRE x PIN_STUB LETHAL — the selector treats a "wires on pins" rake as the
        lethal it is, and picks the combo that clears it by PLACEMENT (opamp:
        align_decaps → rake 0 AND crossing 0) rather than leaving a rake (default
        {}) or trading it for a crossing (a reroute). A fixture that never rakes has
        this slot 0 throughout, so its pick is unchanged — only raking fixtures move.
      * ``detect_wire_body_lethal`` — a wire cutting a foreign body
        (``wire_through_body``) or a different-net wire×wire crossing reads as a
        connection KiCad never makes; the selector can never pick a combo that
        introduces one in exchange for a smaller area. The shipped corpus is already
        0 on both, so this only HARDENS picks (rejects a future crossing-for-area
        trade), it doesn't move any current pick.

    Overlay-shorts (``detect_overlay_short``) used to be handled ONLY by the orient
    override in the registry (rank-1 orient lever) via ``_overlay_short_count`` and
    kept out of this lex so an overlay reduction could not override the honest-area
    anti-sprawl objective. SR-1536 (2026-09-07) made them the ``score_schematic``
    DEFAULT — the one ERC-invisible visual short was invisible to the frame that
    decides what ships — so this lex now carries them too (the override is still
    the rank-1 lever's own gate). We serialize FAITHFULLY (``driven_power_nets`` — the same emission
    build_project ships and ``_serialized_visual`` measures) so the selector's lethal
    measure is the artifact's, never the driven-power-blind variant that fabricates
    bq's 2 phantom overlay-shorts.

    SR-628 — this is NOT the shipped artifact's frame, and the split is deliberate.
    The final emit (``build_sch`` / ``golden.SERIALIZE_KW``) additionally applies
    ``center_on_page`` + ``relocate_crossing_stubs`` + ``horizontal_fields`` +
    ``hide_placeholder_pin_numbers``; ``horizontal_fields`` in particular changes
    annotation bboxes (wider horizontal vs narrow vertical text), so folding it in
    here would perturb selection corpus-wide (see serialize_to_file's NOTE — it was
    measured to introduce wire lethals when turned on mid-pipeline). The selector
    therefore scores this cheap legacy frame, and the frames MEASURABLY diverge
    where a final-emit fix is load-bearing (tps65263: (0,3,..) here vs (0,1,..)
    shipped — both label_over_annotation HARDs are final-emit-cleared). Any GATE
    asserting what the user gets must score the ship frame instead:
    ``verification.invariants.shipped_lex`` (the corpus lethal/HARD floor does)."""
    import tempfile as _tf
    from pathlib import Path as _Path

    from ..sch.boundary_score import score_schematic
    from .motif_cost import motif_segments
    from .serialize import serialize_to_file
    try:
        with _tf.TemporaryDirectory() as td:
            out = _Path(td) / "candidate.kicad_sch"
            _frame: dict = {}
            serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4",
                              driven_power_nets=getattr(res, "driven_power_nets", None),
                              frame_out=_frame)
            # SR-3431 / SR-3453: serialize_to_file centres the sheet on the page, so
            # the motif's wires (in the geometry's own frame) move by the same
            # shift before the scorer matches them against the sheet's wires.
            _motif = motif_segments(res.geometry,
                                    offset=_frame.get("translation", (0.0, 0.0)))
            # Phase 4 (2026-06-09): the net_merge / wire_over_pin_stub /
            # wire_body_lethal detectors are now the CANONICAL ``score_schematic``
            # default (the one lethal surface every consumer shares), so this no
            # longer opts them in explicitly — the selector and the bare scorecard
            # scorer read the SAME definition (test_cross_consumer_lethal). The
            # `detect_overlay_short` is ALSO the default since SR-1536 (it was kept
            # OFF here, handled only by the orient override / ratchet).
            # ``emit_frame`` (SR-1534-SR-1536): the connection_aware_orient gate
            # runs INSIDE _run_once and decides emission, not selection — it
            # pins the pre-SR-1534 pricing like every other in-pipeline scorer
            # call (see glue._ship_frame_lex_cost for the measurement).
            # ``emit_frame`` (SR-1534-SR-1536): the connection_aware_orient gate
            # runs INSIDE _run_once and decides emission, not selection — it
            # pins the pre-SR-1534 pricing like every other in-pipeline scorer
            # call (see glue._ship_frame_lex_cost for the measurement).
            # Folding the overlay-short family INTO this lex was measured and
            # rejected (2026-09-08): it re-ranks, and lmr33630's recorded emit
            # went (0,4,0,6) -> (1,4,0,16). The gate's overlay VETO lives in
            # _orient_metrics / _gate_connection_aware_orient instead.
            if emit_frame:
                # SR-2188: SR-2156's dangling-wire-end HARD is pinned OFF here like at
                # every other in-_run_once scorer call. Left on, the orient gate
                # priced a stub in its TRIAL orientation (ERC-real in that frame,
                # never in the shipped one) and steered tps61088's emission, so the
                # registry moved off its recorded combo to a pick that ships a
                # power_symbol_inside_body HARD the recorded one does not carry.
                return score_schematic(out, spec=circuit,
                                       detect_unconnected_wire_endpoints=False,
                                       motif_segments=_motif,
                                       **selection_lens_kwargs()).lex_tuple()  # SR-1548
            # SELECTION is pinned to the pre-SR-1534 frame as well (2026-09-08),
            # each half measured on its own:
            #   * detect_ink_overlaps ON here moved regulator_with_fb_and_indicator
            #     to {decap_anchor, port_labels, lane_arbiter}, which places TWO
            #     PARTS OFF-PAGE (the production frame is blind to off-page, SR-279)
            #     — it traded the PGIND HARD for a worse sheet;
            #   * detect_overlay_short ON here moved same_net_doubled_wire to
            #     {decap_anchor, align_decaps, port_labels} (eyeball (0,0,2,4) ->
            #     (0,0,2,6), decap_glyph_only 3 > ceiling 2) and lm2662 to
            #     {connection_aware_orient, port_labels} (eyeball (0,4,0,5) ->
            #     (2,1,1,4): two LETHALs the recorded pick does not carry).
            # Both are the SR-1458 pattern (a scorer change that moves a pick the
            # selector's own frame cannot judge). Flipping the selector's ruler
            # is the adoption lane's job — the full sweep, an eyeball
            # adjudication per moved pick, the combo/canon re-record through
            # the gate. The floors, the MCP tools, refine_region and diagnose
            # carry the new pricing today; test_cross_consumer_lethal records
            # the split this leaves.
            # #443: a foreign item in an IC's pin-name strip, priced here only
            # when ``pin_label_strip.IN_SELECTION`` is on (OFF — see its note).
            from ..sch import pin_label_strip as _pls
            return score_schematic(out, spec=circuit, motif_segments=_motif,
                                   detect_pin_label_strip=_pls.IN_SELECTION,
                                   **selection_lens_kwargs()).lex_tuple()  # SR-1548
    except Exception:
        return None


def _serialized_visual(res, circuit) -> tuple[int, int]:
    """H2: faithful ``(overlay, crossing)`` visual-short counts off the SERIALIZED
    candidate (the artifact, stubs included — not ``geometry.wires``, which omits
    power-symbol stubs and was the session-3 blind spot). Kept SEPARATE from
    ``_serialized_lex`` so the existing lethal/HARD/SOFT + honest-area gate is provably
    untouched; this is purely an ADDED monotone guard the selector consults so no lever
    movement can be picked that raises a visual short. Returns ``(0, 0)`` on failure
    (a candidate that can't be measured is treated as visual-short-clean — the genuine
    lethal/HARD gate and the build-time emit-block (H1) still backstop it), counted in
    :data:`run_stats.UNMEASURED`."""
    import tempfile as _tf
    from pathlib import Path as _Path

    from ..sch.boundary_score import score_schematic, visual_short_counts
    from .overlay_runs import overlay_count_by_run_from_file
    from .serialize import serialize_to_file
    try:
        with _tf.TemporaryDirectory() as td:
            out = _Path(td) / "candidate.kicad_sch"
            # Serialize the way the artifact is actually SHIPPED (driven_power_nets ⇒
            # the real PWR_FLAG / power-symbol emission), so the guard measures what
            # build_project + the H1 emit-block see — not the driven-power-blind variant
            # _serialized_lex uses (bq reads (2,0) without it vs (0,0) with it).
            serialize_to_file(res.geometry, res.parts, res.catalog, out,
                              driven_power_nets=getattr(res, "driven_power_nets", None))
            sc = score_schematic(out, spec=circuit, detect_net_merge=True,
                                 **selection_lens_kwargs(overlay_short=True))  # SR-1548
            # SR-3657: one short per wire RUN across a glyph (``overlay_runs``).
            overlay = overlay_count_by_run_from_file(sc, out)
        return overlay, visual_short_counts(sc)[1]
    except Exception:
        run_stats.bump_unmeasured("visual_short")
        return (0, 0)


def _serialized_caption_overlaps(res, circuit=None) -> tuple[int, int]:
    """``(caption × foreign defects, caption × caption)`` off the SERIALIZED
    candidate — the ``cap_caption_decrowd`` lever's trigger and Improvement metric.

    SR-2452: this used to count caption × caption keep-out bbox pairs only, with a
    strict ``<`` compare. It was blind to a caption the move put ON foreign ink (a
    body, a wire, a net label, a power glyph — the scorer's own HARD
    ``annotation_over_foreign_body`` / ``label_over_annotation``), so the lever's
    candidate could be KEPT for trading a caption × caption pair for a caption on
    a wire; and a bbox TOUCH (a shared edge that comes out as a 1e-14 mm sliver
    depending on page position, SR-2369/SR-2400) counted as an overlap, so the lever
    could be TRIGGERED by float noise.

    It now returns the pair :func:`sch.caption_overlaps.caption_overlap_counts`
    gives the refine pass (SR-1956): the first slot is read off the scorer's OWN
    pair verdicts (SOFT or worse, one caption and one obstacle of another symbol)
    on the selection lens ``_serialized_lex`` scores — same sheet (``paper="A4"``,
    ``driven_power_nets``), same ``score_schematic`` flags — and the second goes
    through ``bbox_touch.overlap_area`` so a touch is not an overlap. Callers
    compare the pair LEXICOGRAPHICALLY: a candidate may not put a caption on
    foreign ink to take it off another caption.

    Returns ``(0, 0)`` on any serialize/parse failure (treated as caption-clean —
    the lethal/HARD gate backstops anything real)."""
    import tempfile as _tf
    from pathlib import Path as _Path

    from ..sch.boundary_score import score_schematic
    from ..sch.caption_overlaps import caption_overlap_counts
    from ..sch.obstacle_pool_parser import build_pool_from_sch
    from .serialize import serialize_to_file
    try:
        with _tf.TemporaryDirectory() as td:
            out = _Path(td) / "candidate.kicad_sch"
            serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4",
                              driven_power_nets=getattr(res, "driven_power_nets", None))
            score = score_schematic(out, spec=circuit, **selection_lens_kwargs())
            # The pool score_schematic built (its own drop_hidden_pin_names
            # default, no faithful pin text): the parse is deterministic, so the
            # uuids the verdicts name are this pool's.
            pool = build_pool_from_sch(out, drop_hidden_pin_names=True,
                                       model_pin_numbers=False)
        return caption_overlap_counts(pool, score)
    except Exception:
        run_stats.bump_unmeasured("caption_overlap")
        return (0, 0)


def _orient_metrics(res, circuit):
    """``(serial_lex, xnet, collinear_diff_net, honest_area, overlay_short)`` for an orientation
    candidate — the same production signals the lever-selector gates on. ``xnet``
    is the different-net wire-crossing count from the emitted geometry (the half of
    the user's directive the serial lex tuple under-weights); the serial lex
    already carries wire_over_pin_stub via ``detect_wire_over_pin_stub=True``.

    ``collinear_diff_net`` is the different-net collinear-overlap count (two
    opposite-rail wires drawn on top of each other — a legibility-SHORT the serial
    lex tuple is BLIND to, Phase B Finding A). Both crossing metrics are measured
    over ``geometry.wires`` (the signal_bus VCC/GND escape stack is wire-on-wire;
    the placement-wip faithful gate additionally folds in power-symbol stubs)."""
    from .layer1_geometry.wire_hygiene import (
        collinear_wire_overlap_different_net as _cdn,
    )
    from .layer1_geometry.wire_hygiene import (
        wire_cross_different_net as _xnet,
    )
    # Emit-time gate (its only caller is glue._gate_connection_aware_orient,
    # inside _run_once) ⇒ the pinned emit frame (SR-1534-SR-1536).
    slex = _serialized_lex(res, circuit, emit_frame=True)
    if slex is None:
        return None
    wseg = [(w.a, w.b, w.net) for w in res.geometry.wires]
    xnet = _xnet(wseg)
    cdn = _cdn(wseg)
    try:
        _, harea = _honest_lex_area(res)
    except Exception:
        harea = float("inf")
    # SR-1536 (2026-09-08): the overlay-short count, scored SEPARATELY (never
    # folded into ``slex`` — that re-ranks, measured: lmr33630's recorded emit
    # went (0,4,0,6) -> (1,4,0,16)). The gate uses it as a VETO only: an
    # orientation that ADDS an overlay short over the baseline is refused —
    # mcu_quad_decoupling's re-orient parked the VDD PWR_FLAG on a GND wire
    # and test_connection_aware_orient saw it the moment score_schematic
    # priced the family by default. Last in the tuple so the greedy ranking
    # is byte-identical except on a full tie of the four metrics.
    overlay = _overlay_short_count(res, circuit)
    return (slex, xnet, cdn, harea, overlay)


def _overlay_short_count(res, circuit) -> int:
    """Overlay-short LETHAL count of the serialized candidate (overlay ON, ink
    pricing pinned OFF like the rest of the emit frame). 0 on any failure —
    an unmeasurable candidate is never vetoed for it (the lex gate still
    stands)."""
    import tempfile as _tf
    from pathlib import Path as _Path

    from ..sch.boundary_score import score_schematic, visual_short_counts
    from .serialize import serialize_to_file
    try:
        with _tf.TemporaryDirectory() as td:
            out = _Path(td) / "overlay.kicad_sch"
            serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4",
                              driven_power_nets=getattr(res, "driven_power_nets", None))
            sc = score_schematic(out, spec=circuit,
                                 **selection_lens_kwargs(overlay_short=True))  # SR-1548
        return visual_short_counts(sc)[0]
    except Exception:
        run_stats.bump_unmeasured("visual_short")
        return 0
