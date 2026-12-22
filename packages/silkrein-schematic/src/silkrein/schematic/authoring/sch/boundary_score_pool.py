"""``score_pool``: run every detector over an obstacle pool and assemble the ``BoundaryScore``,
including the structural-demotion revoke for colliding labels.

Split out of :mod:`boundary_score` (SR-1978); re-exported there.
"""
from __future__ import annotations

from collections.abc import Sequence

from .boundary_score_attach import (
    _build_body_net_index,
    _detect_critical_attach_far,
    _resolve_dcdc_loop_wires,
)
from .boundary_score_escalate import (
    _detect_cluster_bbox_overlap,
    _detect_cross_cluster_wires,
    _escalate_dense_wire_clusters,
    _escalate_stacked_annotations,
)
from .boundary_score_model import (
    _LABEL_KINDS,
    DEFAULT_COSMETIC_AREA_THRESHOLD_MM2,
    BoundaryScore,
    CriticalAttach,
    Tier,
    Violation,
    ViolationKind,
    _overlap_center,
)
from .boundary_score_pins import (
    _build_pin_effective_anchor_set,
    _build_pin_owning_body,
)
from .boundary_score_sheet import (
    detect_outside_sheet,
)
from .boundary_score_wires import (
    _build_wire_connectivity,
    _detect_lethal_net_merge,
    _detect_lethal_wire_through_pin,
    _infer_wire_nets,
    _wire_components_by_uuid,
    _wire_terminates_at_own_pin,
)
from .obstacle_pool import Kind, ObstaclePool
from .overlap_index import overlap_pairs

# ----------------------------------------------------------------
# Public scoring entry points
# ----------------------------------------------------------------


_TEXT_COLLISION_KINDS = frozenset({
    ViolationKind.LABEL_OVER_LABEL,
    ViolationKind.LABEL_OVER_PIN_TEXT,
    ViolationKind.LABEL_OVER_ANNOTATION,
    ViolationKind.INTER_NET_LABEL_OVERLAP,
})


def _revoke_structural_demotion_for_colliding_labels(
    pool: ObstaclePool, score: BoundaryScore,
) -> None:
    """SR-984 — re-promote a COSMETIC ``STRUCTURAL_PIN_LABEL`` demotion to the
    HARD kind it demoted from when the demoted label ALSO has a text
    collision. The exemption exists because a lone label on a pins-inside-
    the-outline symbol can't move without editing the library; a label that
    is simultaneously stacked on other text is not that case — the stack is
    the defect and the demotion was hiding it.

    Only the label×body / power×body demotions carry a label-class obstacle
    in ``items``; the wire-stub STRUCTURAL_PIN_LABEL records (wire + body)
    are untouched by construction. Mutates ``score`` in place.
    """
    import dataclasses
    label_kinds = set(_LABEL_KINDS) | {Kind.POWER_SYMBOL}
    colliding: set[str] = set()
    for v in score.all():
        if v.kind in _TEXT_COLLISION_KINDS:
            for u in v.items:
                ob = pool.get(u)
                if ob is not None and ob.kind in label_kinds:
                    colliding.add(u)
    if not colliding:
        return
    keep: list[Violation] = []
    for v in score.cosmetic:
        if v.kind is not ViolationKind.STRUCTURAL_PIN_LABEL:
            keep.append(v)
            continue
        label = next(
            (pool.get(u) for u in v.items
             if u in colliding and pool.get(u) is not None
             and pool.get(u).kind in label_kinds),
            None,
        )
        if label is None:
            keep.append(v)
            continue
        promoted_kind = (
            ViolationKind.POWER_SYMBOL_INSIDE_BODY
            if label.kind is Kind.POWER_SYMBOL
            else ViolationKind.LABEL_INSIDE_BODY
        )
        revoked_note = (
            " — structural exemption revoked: the label also collides "
            "with other text"
        )
        score.hard.append(dataclasses.replace(
            v, tier=Tier.HARD, kind=promoted_kind,
            description=v.description + revoked_note,
        ))
    score.cosmetic = keep
    # SR-1552: under the ink frame the connector-strip case is no longer demoted to
    # COSMETIC — it is SOFT ``label_on_connector_strip`` while the text only
    # touches the outline. The SR-984 contract still holds for it: a strip label
    # that ALSO collides with other text is the stack, not the lone idiom, and
    # stays HARD (mosfet_gate_drive's GPIO, on the strip AND over a pin name,
    # was HARD before SR-1552 through the cosmetic record above).
    keep_soft: list[Violation] = []
    for v in score.soft:
        if (v.kind is ViolationKind.LABEL_ON_CONNECTOR_STRIP
                and any(u in colliding for u in v.items)):
            score.hard.append(dataclasses.replace(
                v, tier=Tier.HARD,
                description=v.description + (
                    " — also collides with other text, HARD"),
            ))
        else:
            keep_soft.append(v)
    score.soft = keep_soft


def score_pool(
    pool: ObstaclePool,
    *,
    cosmetic_area_threshold_mm2: float = DEFAULT_COSMETIC_AREA_THRESHOLD_MM2,
    critical_attachments: Sequence[CriticalAttach] | None = None,
    detect_net_merge: bool = False,
    detect_net_merge_pins: bool = False,  # OPT-IN (SR-249): also color wire
    # components by pin-tip endpoint coincidence, so two label-less
    # WIRE-rendered nets bonded on a shared vertex read as the LETHAL
    # net_merge they are at the netlister. Default OFF ⇒ byte-identical;
    # the wire-hygiene gates + report-only validation surfaces opt in.
    detect_net_merge_t_junctions: bool = False,  # OPT-IN (SR-1197): also treat a
    # wire ENDPOINT on another wire's INTERIOR as the connection KiCad makes.
    # Default OFF — see _detect_lethal_net_merge for the adjudicated
    # false-positive list that keeps it opt-in.
    detect_annotation_stack: bool = False,
    detect_wire_over_pin_stub: bool = False,
    detect_overlay_short: bool = False,
    detect_wire_body_lethal: bool = False,
    detect_pin_text_pile: bool = False,
    detect_glyph_pierce: bool = False,
    detect_wire_through_caption: bool = False,  # OPT-IN (SR-1289): a wire whose
    # CENTRELINE spans a part's caption is drawn THROUGH the text, and reads
    # as a HARD rather than the graze the (unreachable) area gate made of it.
    # See the constant's note for the arithmetic and the census.
    #
    # ⚠ OPT-IN for the same reason SR-1197's T-junction pass is: the predicate
    # is right, but promoting it moves the corpus. Measured default-ON over
    # the affected set: 12 gates fail — ratchets, ceilings, gold-regression
    # and lever gates that count the kind, e.g.
    #   test_sch_gd_does_not_regress_toward_gold[bq25622_charger|flasher_astable]
    #   test_annotation_over_annotation_kind_under_ceiling[signal_bus_crossing]
    #   test_exp_g_wire_over_pin_text_ratchet[crystal_rotated]
    # None of those is evidence the scoring is wrong — they are frozen numbers
    # taken under the old (mis)pricing. Flipping the default is a re-record
    # lane with a measured before/after per gate, not part of this fix.
    detect_text_eclipse: bool = False,  # OPT-IN (SR-984): different-net
    # label×label eclipses classify HARD/LETHAL ``label_over_label`` instead
    # of SOFT, full-glyph ``*_over_*text`` eclipses promote one tier, and a
    # STRUCTURAL_PIN_LABEL demotion is revoked when the same label ALSO
    # collides with other text. Default OFF ⇒ every emission-path caller's
    # lex is byte-identical; the eyeball-truth diagnose surface opts in.
    detect_ink_overlaps: bool = False,  # SR-1534/SR-1535/SR-1536 (2026-09-08): price
    # overlaps by INK. Same-net label×label on text zones (≥50 % gone ⇒ HARD
    # label_over_label, else SOFT, collinear duplicates on one wire run
    # cosmetic); BODY×LABEL on the label's text zone (the 2.54 mm connection
    # pad reaches 1.27 mm into every Device:R bbox with zero ink) with the
    # structural demotion gated on the connector idiom (aspect ≥ 5 or a
    # ``Connector*`` symbol) and a glyph's own ``#PWR`` pin never counting as
    # the body's; BODY×POWER_SYMBOL three-tiered (own-net pin axis cosmetic,
    # own-net body HARD, foreign LETHAL under detect_overlay_short); an
    # uncoloured wire across a glyph is unknown, not foreign.
    #
    # ⚠ OPT-IN here for exactly the reason the docstring gives for every
    # other flag: the in-memory refine passes minimise THIS lex, and measured
    # with the new pricing folded into them the corpus re-emitted 21 of 101
    # fixtures at their RECORDED combos, 13 WORSE on the eyeball lens (six —
    # adp5052, debug_header_bdm26, i2c_bidir_ports, lm2662, lt3045,
    # opamp_difference — gaining inter_net_wire_crossing / wire_through_body
    # / wire_through_foreign_pin LETHALs they did not carry), 7 better, 1
    # same. That is the SR-1458 pattern; adopting it inside refine is its own
    # adjudicated lane. ``score_schematic`` (selector, floors, MCP tools, both
    # lenses) turns it ON by default.
    pin_nets: dict[str, str] | None = None,
    dcdc_loop_nets: list[frozenset[str]] | None = None,
    cache: "ScoreCache" | None = None,  # noqa: F821 — score_cache.ScoreCache, duck-typed
    exempt_pin_text_label_pairs: frozenset | None = None,
    sheet_rect: tuple[float, float, float, float] | None = None,  # OPT-IN
    # (SR-279): price content outside the page. None ⇒ byte-identical (the
    # in-memory refine callers pass nothing); diagnose/scorecard surfaces
    # pass the artifact's page rect via score_schematic(detect_outside_sheet=).
    detect_unconnected_wire_endpoints: bool = False,  # SR-2156: HARD per wire END
    # touching nothing (ERC ``unconnected_wire_endpoint``). ON in
    # ``score_schematic`` (selector, floors, MCP tools, both lenses); OFF here so
    # the in-memory refine frames stay byte-identical.
    detect_label_struck_by_own_wire: bool = False,  # SR-2177 REPORTER: HARD per label
    # whose text is drawn along its own wire / pin line. ON only in the eyeball
    # lens (see ``score_schematic``).
    detect_wire_through_text: bool | None = None,  # SR-3292: None follows
    # ``wire_through_text.IN_EVERY_FRAME`` so every frame prices it alike.
    own_pin_tip_ends_clear_of_name: bool = False,  # SR-2840 READER LENS: a wire that
    # ENDS on a pin's own tip is not over that pin's name. ON only where a finished
    # sheet is read (the floors' ``shipped_lex``); OFF in every emission frame.
) -> BoundaryScore:
    """Walk every overlap in the pool, classify into tiers.

    ``pin_nets`` (``"REF.PAD" → net``, spec-derived; see
    :func:`_pin_nets_from_spec`) lets the LETHAL detectors recognise INTENDED
    same-net bonds the pool geometry can't prove — a wire tapping a same-net pin,
    a rail glyph on its own net's part. None/empty → the spec-less surface is
    byte-identical (the in-memory refine callers pass nothing).

    The pool itself doesn't need to know which obstacles are which
    net — the parser populated ``Obstacle.name`` with net names for
    wires / labels / power symbols, and ``Obstacle.kind`` is the
    dispatch axis for tier classification.

    Pairwise scan is O(N²). For solar_charger (~250 obstacles per
    sheet) that's ~30k pairs — under a second. A spatial index can
    bolt on later if profiling warrants.
    """
    score = BoundaryScore()
    # SR-3292: with the switch on, every frame prices a wire through text AND the
    # LETHAL wire kinds; pricing the first alone let the refine buy text
    # clearance with crossings and pin-stub rakes it could not see.
    from . import wire_through_text as _wtt
    wire_through_text_on = _wtt.resolve(detect_wire_through_text)
    if wire_through_text_on and _wtt.IN_EVERY_FRAME and _wtt.LETHAL_WIRES_IN_EVERY_FRAME:
        detect_overlay_short = detect_wire_over_pin_stub = detect_wire_body_lethal = True

    # Critical-net proximity: impedance-critical parts (decouplers,
    # crystals + load caps) placed too far from their attach pin. Opt-in
    # via ``critical_attachments`` — bare-pool scoring stays unchanged.
    for v in _detect_critical_attach_far(critical_attachments):
        score.append(v)

    # Pre-build wire net inference for both the LETHAL pin-crossing
    # check and the new wire/label vs wire dispatch. The wire-endpoint
    # union-find is built ONCE and shared by every global pass below
    # (S5.1, SR-197 — it used to be rebuilt 4× per call). With a caller
    # ``cache`` (S6-a0, SR-197: descent-shaped callers score near-identical
    # frames back to back), the three global passes are memoized on their
    # exact input surface — a hit reuses prior outputs byte-identically by
    # purity; ``cache=None`` is verbatim the original path.
    if cache is None:
        _conn = _build_wire_connectivity(pool)
        wire_nets_by_uuid = _infer_wire_nets(pool, _conn)
        _conn_resolved = None
        _cached_merges = None
    else:
        _conn, _conn_resolved, wire_nets_by_uuid, _cached_merges = (
            cache.connectivity_globals(pool, detect_net_merge=detect_net_merge))

    # Resolve each recipe-derived DCDC power-loop (switch node + output +
    # decoupled rails) to the WIRE UUIDs in it, so the pairwise classifier can
    # exempt crossings WHERE BOTH wires sit inside the same converter's loop —
    # the cap/inductor-to-switch routing is intentionally tight. None → no
    # converter on this sheet → exemption never fires (byte-identical).
    dcdc_loop_wires = _resolve_dcdc_loop_wires(
        pool, pin_nets, wire_nets_by_uuid, dcdc_loop_nets)
    # SR-1458: each wire's union-find component root, from the SAME connectivity
    # the net inference above used — so "same component" and "same coloured
    # net" can never disagree about which wires are bonded.
    wire_component_by_uuid = _wire_components_by_uuid(
        pool, conn=_conn, conn_resolved=_conn_resolved)

    # LETHAL: foreign-pin crossings. Done first; these are not bbox-
    # overlap pairs but interior-point geometry on each wire.
    for v in _detect_lethal_wire_through_pin(
            pool, pin_nets, wire_nets_by_uuid=wire_nets_by_uuid, conn=_conn,
            conn_resolved=_conn_resolved):
        score.append(v)

    # LETHAL: net merges (multiple_net_names) — two nets bonded on one
    # wire component via a shared vertex / label coincidence, which the
    # pin-interior check above can't see. Opt-in (``detect_net_merge``):
    # it's a conservative subset of KiCad's multiple_net_names (verified
    # against ERC: catches 2-3 of the 3-5 real shorts on dense solar
    # sheets, no false positives), but enabling it globally would change
    # every existing score (solar baseline + any fixture with an
    # incidental label coincidence). The autoplacer opts in so its
    # accept gate rejects merge-producing layouts; the default-off path
    # keeps all other scoring byte-identical until the placer's
    # pre-existing merges are driven down and a global re-baseline lands.
    if detect_net_merge:
        # ``_cached_merges`` (S6-a0): the memo materialized this exact
        # violation stream on the frame's first score — the detector is a
        # pure function of the pool, so replaying it here (same append
        # point, same order) is byte-identical to re-running it. The memo
        # never carries the SR-249 pin coloring (its input surface predates
        # the flag), so a pin-coloring caller always computes fresh.
        if detect_net_merge_pins or detect_net_merge_t_junctions:
            for v in _detect_lethal_net_merge(
                    pool, _conn,
                    pin_nets=pin_nets if detect_net_merge_pins else None,
                    t_junctions=detect_net_merge_t_junctions):
                score.append(v)
        else:
            for v in (_cached_merges if _cached_merges is not None
                      else _detect_lethal_net_merge(pool, _conn)):
                score.append(v)

    # HARD: cross-cluster wires. Architectural rule: inter-cluster
    # connections must be labels. Each crossing is one HARD; the
    # cluster-architecture refactor's job is to drive these to zero
    # by demoting cross-cluster nets to labels.
    for v in _detect_cross_cluster_wires(pool):
        score.append(v)

    # HARD: cluster bbox overlap. Two clusters' visual rectangles
    # spilling into each other confuses the reader about subsystem
    # membership. Surfaced as a real violation so the autoplacer's
    # accept gate refuses moves that grow a cluster into its
    # neighbour.
    for v in _detect_cluster_bbox_overlap(pool):
        score.append(v)

    # Pre-build the "effective pin anchor" index for the structural-
    # pin-label discriminator (used by HARD label/power_symbol
    # classifications). Includes both direct pin-tip coords AND
    # the far end of single-wire stubs from a pin (the dominant
    # KiCad authoring pattern: label at stub end, not at pin tip).
    # Built once per call so the per-pair check is O(1).
    pin_tip_anchors = _build_pin_effective_anchor_set(pool)

    # Pre-build the pin → owning-body index for the body-stub
    # discriminator. Lets us recognize "this wire endpoint is on
    # THIS body's pin" regardless of pin extension length.
    pin_owning_body = _build_pin_owning_body(pool)

    # Spec-derived net-intent index: body → the nets on its own pins. Lets the
    # BODY×POWER classifier exempt a rail glyph drawn on its OWN net's part (an
    # intended marker, not a visual short). Empty without ``pin_nets`` (spec-less).
    body_nets = _build_body_net_index(pool, pin_nets or {}, pin_owning_body)

    # Pairwise bbox scan for HARD / SOFT / COSMETIC, over the overlapping pairs the
    # uniform grid finds (``overlap_index``): the all-pairs scan's pairs, in its
    # ascending (i, j) order, so the (a, b) assignment, the appended violation list
    # and the dense-wire-cluster escalation below are the old loop's. With a caller
    # ``cache`` the pairs carry over from its last frame (SR-3044).
    # Every per-pair rule reads the same scan-wide facts; build them once (SR-1670).
    from .pair_classify import PairContext, classify_pair
    pair_ctx = PairContext(
        cosmetic_area_threshold_mm2=cosmetic_area_threshold_mm2,
        pin_tip_anchors=pin_tip_anchors, pool=pool, pin_owning_body=pin_owning_body,
        wire_nets_by_uuid=wire_nets_by_uuid, wire_component_by_uuid=wire_component_by_uuid,
        body_nets=body_nets, dcdc_loop_wires=dcdc_loop_wires,
        detect_annotation_stack=detect_annotation_stack,
        detect_wire_over_pin_stub=detect_wire_over_pin_stub,
        detect_overlay_short=detect_overlay_short,
        detect_wire_body_lethal=detect_wire_body_lethal,
        detect_pin_text_pile=detect_pin_text_pile, detect_glyph_pierce=detect_glyph_pierce,
        detect_text_eclipse=detect_text_eclipse,
        detect_wire_through_caption=detect_wire_through_caption,
        pin_nets_by_pin=pin_nets, detect_ink_overlaps=detect_ink_overlaps,
    )
    obs = list(pool.iter_obstacles())
    pairs = overlap_pairs(obs) if cache is None else cache.overlaps.pairs(obs)
    for i, j, area, classified in pairs:
        if not classified:              # ``classify_pair`` is None for these kinds
            continue
        a, b = obs[i], obs[j]
        if True:
            # Skip wire-over-pin-text when the wire terminates at that
            # pin — legitimate wire-to-pin connection grazes the
            # pin_text bbox edge by design.
            if ((a.kind is Kind.WIRE_SEGMENT and b.kind is Kind.PIN_TEXT)
                    or (a.kind is Kind.PIN_TEXT and b.kind is Kind.WIRE_SEGMENT)):
                wire = a if a.kind == Kind.WIRE_SEGMENT else b
                pin_text = b if a.kind == Kind.WIRE_SEGMENT else a
                # SR-2840: the name's ``anchor`` is its box CENTRE, so the
                # helper also asks the pin's own tip (``…/pintip/<i>``),
                # where a connecting wire actually ends.
                if _wire_terminates_at_own_pin(
                        wire, pin_text, pool, own_tip=own_pin_tip_ends_clear_of_name):
                    continue

            # SR-192 S3 (measurement-path calibration, faithful_pin_text only —
            # ``exempt_pin_text_label_pairs`` is None everywhere else): a plain
            # label's invisible connection-pad strip on its OWN pin's text
            # keepout is bookkeeping over the bare stub, not ink. Precomputed
            # own-pin ∧ pad-only pairs skip classification entirely (no
            # label_over_pin_text SOFT, no sub-threshold graze cosmetic).
            if (
                exempt_pin_text_label_pairs
                and {a.kind, b.kind} == {Kind.PIN_TEXT, Kind.LABEL}
            ):
                _pt, _lb = (a, b) if a.kind == Kind.PIN_TEXT else (b, a)
                if (_pt.uuid, _lb.uuid) in exempt_pin_text_label_pairs:
                    continue

            result = classify_pair(a, b, area, pair_ctx)
            # The append happens inside the iteration so density
            # escalation (below) sees the full picture.
            if result is None:
                continue
            tier, kind, description = result
            score.append(Violation(
                tier=tier,
                kind=kind,
                items=(a.uuid, b.uuid),
                overlap_area_mm2=area,
                location=_overlap_center(a.bbox, b.bbox),
                description=description,
            ))

    # #559: label text KiCad draws past the pool box, over a body the box stops short of.
    if detect_ink_overlaps:
        from .label_body_ink import detect_label_text_past_box
        for v in detect_label_text_past_box(pool, pair_ctx):
            score.append(v)

    # Second pass: escalate dense wire-overlap clusters to HARD.
    # Individual SOFT entries remain so the breakdown is legible;
    # one aggregate HARD per cluster surfaces the readability
    # failure as a top-tier violation.
    _escalate_dense_wire_clusters(score)

    # Anchor-proximity pass for stacked same-net annotations whose
    # rendered glyphs visually overlap but whose bbox models do not.
    # Operates on the raw pool; complements the violation-density
    # pass above.
    _escalate_stacked_annotations(pool, score)

    # Structural-demotion revocation (SR-984, opt-in): the STRUCTURAL_PIN_LABEL
    # exemption ("symbol places pins inside the body") is right for a LONE
    # label; a label that ALSO collides with other text used that hole to
    # vanish a triple-stack into cosmetic. Runs after the pairwise pass so it
    # sees every text collision; flag-gated so flag-off order/counts are
    # untouched.
    if detect_text_eclipse:
        _revoke_structural_demotion_for_colliding_labels(pool, score)

    # Off-sheet content pass (SR-279, opt-in): appended last so every
    # sheet_rect=None caller's violation ORDER is untouched, not just
    # the counts.
    if sheet_rect is not None:
        for v in detect_outside_sheet(pool, sheet_rect):
            score.append(v)

    # SR-3146: a wire across a drawn bus. Runs only when the pool carries a bus, so
    # every bus-free sheet's violation list is untouched.
    if getattr(pool, "bus_segments", None) or getattr(pool, "bus_entries", None):
        from .bus_ink import detect_label_over_bus, detect_wire_across_bus
        for v in (*detect_wire_across_bus(pool), *detect_label_over_bus(pool)):
            score.append(v)

    # Dangling wire ends (SR-2156, opt-in here): appended last, after the
    # off-sheet pass, so a flag-off caller's violation ORDER is untouched.
    if detect_unconnected_wire_endpoints:
        from .unconnected_wire_endpoint import detect_unconnected_wire_endpoints as _dangling
        for v in _dangling(pool):
            score.append(v)

    # Labels struck through by their own wire (SR-2177, opt-in here): last, so a
    # flag-off caller's violation ORDER is untouched.
    if detect_label_struck_by_own_wire:
        from .label_struck_by_own_wire import detect_label_struck_by_own_wire as _struck
        for v in _struck(pool, wire_nets_by_uuid):
            score.append(v)

    # Foreign wires through text, per crossing (SR-3292): last, so a flag-off
    # caller's violation ORDER is untouched.
    if wire_through_text_on:
        for v in _wtt.detect_wire_through_text(pool, wire_nets_by_uuid):
            score.append(v)

    return score
