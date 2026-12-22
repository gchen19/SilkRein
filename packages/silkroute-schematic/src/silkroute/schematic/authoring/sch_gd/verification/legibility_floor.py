"""L6 — legibility-as-fault-handling floor.

The readability contract a build must hold REGARDLESS of motif success: when a motif recognizer
misses (placeholder/inappropriate components, incomplete topology, out-of-scope structure — the
multi-rail bucks) the generic fallback must still be legible. This module names the legibility-defect
kinds as one coherent floor and measures them per fixture, so a hard no-regression gate can ratchet
them toward zero as the L1-L5 fallback work lands.

See ``design/sch_gd_motif_failure_legibility_scoping_2026-06-29.md``.
"""
from __future__ import annotations

import tempfile
from pathlib import Path

# The legibility-defect kinds — pure readability failures. Most are already lethal/HARD in the tier
# scorer; the floor names them as ONE contract so the fault-handling fallback can be gated on the
# specific readability surface (not just the tier totals), and ratcheted per-kind. Two groups:
#   * pin/label text legibility (the dense single-edge column's stacked labels)
#   * wire legibility (a net raked across a pin column, or two nets crossing, or a pierced glyph)
LEGIBILITY_KINDS: frozenset[str] = frozenset({
    "dense_anchor_cluster",         # N same-net glyphs / pin labels chain-clustered on one edge
    "pin_text_over_pin_text",       # two pins' labels overlap
    "label_over_pin_text",          # a net label over a pin's text
    "wire_over_pin_stub",           # a net raked across a foreign pin's stub (the tps59124 mass)
    "inter_net_wire_crossing",      # two different nets' wires cross
    "annotation_over_foreign_body", # a ref/value caption over another part's body
    "label_over_annotation",        # a net label over a caption
    "wire_through_own_power_body",   # a power glyph pierced by its own wire
    "divider_as_floaters",          # a 2-R divider drawn as separated floaters (SR-182 intent gap)
    "inter_net_power_symbol_overlap",  # a GND glyph drawn on a foreign rail's glyph — reads as
                                    # the rails bonded, ERC-silent (SR-280; enrolled 2026-07-16 so
                                    # the rescue ladder can see + clear it via power_glyph_destack)
    "label_over_label",             # two DIFFERENT-net labels' texts eclipsing (SR-984; enrolled
                                    # 2026-08-19 with the SR-985 label_eclipse_slides lever landing —
                                    # both corpus carriers (tps546c23, tps546c25) clear under their
                                    # re-recorded combos, so the floor ratchets the kind at zero)
    "wire_detour",                  # a two-terminal run drawn far longer than its route
                                    # around the bodies (SR-1605). #129: the SR-3598 human ballot
                                    # saw it on 3 of 3 one-defect pairs. EYEBALL lens only:
                                    # every emission-deciding frame pins the detour reporter
                                    # off (``corpus_render.diagnose(ink_overlaps=False)``), so
                                    # this enrolment reaches the floor and the SR-2035 fold guard
                                    # (``registry_select._legibility_not_worse``), not the
                                    # rescue ladder or the in-run gates
    "unconnected_wire_endpoint",    # a wire end that touches nothing — KiCad ERC's
                                    # ``unconnected_wire_endpoint`` (SR-2156), a dangling stub.
                                    # #129: the SR-3598 human ballot saw it on 3 of 3 pairs.
                                    # Every diagnose lens scores it (``score_schematic``'s
                                    # default), so this reaches the floor, the rescue ladder
                                    # and the in-run legibility gates alike
})

# Tier of each legibility kind (mirrors the boundary scorer's tiers). The floor gate
# ratchets the (lethal, hard, soft) TIER tuple lexicographically — NOT per-kind — so a
# net-positive routing trade that removes N lethal rakes at the cost of one other
# lethal/hard kind (the L2 dense-column un-rake: e.g. tps546c25 lethal 15→4 while hard
# 6→8) is ALLOWED, while any rise not bought by a higher-tier drop is rejected.
# (User decision 2026-06-29: per-tier no-regression, not per-kind.)
KIND_TIER: dict[str, str] = {
    "wire_over_pin_stub": "lethal",
    "inter_net_wire_crossing": "lethal",
    "inter_net_power_symbol_overlap": "lethal",
    "wire_through_own_power_body": "hard",
    "dense_anchor_cluster": "hard",
    "label_over_annotation": "hard",
    # SR-984 — different-net label texts eclipsing each other (the scorer tiers
    # a ≥60 %-obscured eclipse LETHAL; the floor's static table takes the
    # conservative "hard"). Landed 08-17 in KIND_TIER + RESCUE_KINDS only
    # (the corpus then shipped uncounted carriers, and floor enrollment would
    # have reported the ruler change as false regressions); SR-985's
    # label_eclipse_slides lever cleared both remaining carriers (tps546c23,
    # tps546c25 — re-measured 2026-08-18 after SR-951/SR-897 cleared lt3045), so
    # the kind is now ALSO in LEGIBILITY_KINDS and the floor ratchets it at
    # zero.
    "label_over_label": "hard",
    "annotation_over_foreign_body": "hard",
    "pin_text_over_pin_text": "soft",
    "label_over_pin_text": "soft",
    "divider_as_floaters": "soft",
    # #129 — SOFT, the tier the scorer gives it (``wire_detour.py``); see the
    # LEGIBILITY_KINDS note for which gates can see it.
    "wire_detour": "soft",
    # #129 — HARD, the tier the scorer gives it (``unconnected_wire_endpoint.py``).
    "unconnected_wire_endpoint": "hard",
    # SR-325 — two shippable LETHAL defect kinds the generic fallback can carry with
    # no matching rescue lever until now. Tiered here (both LETHAL — a power glyph
    # on a foreign body reads as the rail bonded to the part; a wire riding a body
    # edge reads as a cut through the part) so ``tier_lex`` scores them for the
    # rescue ladder's strict-tier-drop gate. Deliberately NOT enrolled in
    # ``LEGIBILITY_KINDS``: the floor baseline / ``legibility_counts`` filter on
    # that set and must stay byte-stable (no false floor regression on a fixture
    # that already ships one uncounted), while the rescue consults a broader set
    # (``RESCUE_KINDS``) that DOES include them. ``wire_on_body`` is never emitted
    # by the boundary scorer (its 0.3 mm-inset interior test misses the edge-ride);
    # the rescue injects its count from ``detect_wire_hygiene`` — see
    # ``registry._final_frame_legibility``.
    "power_glyph_on_body": "lethal",
    "wire_on_body": "lethal",
    # SR-985 rung 1 — a pin label whose glyph lands inside its OWN body outline
    # (interior-pin symbols: DB9s, transistor circles, valve envelopes; HARD
    # in the diagnose lens when SR-984 revokes the structural demotion). Same
    # discipline as SR-325: tiered here + RESCUE_KINDS so the ladder can gate
    # the ``interior_pin_labels`` rung on it, deliberately NOT in
    # ``LEGIBILITY_KINDS`` (the floor baseline stays byte-stable; the
    # demoted-cosmetic twin ``structural_pin_label`` stays untired for the
    # same reason — ``tier_lex`` is a 3-tuple and a cosmetic can never
    # express the strict tier drop the ladder's accept demands).
    "label_inside_body": "hard",
    # SR-897 — two captions (Reference/Value) printed on top of each other,
    # enrolled for exactly the SR-325 reason above: it is a shippable defect
    # whose only clearing lever (``connection_aware_orient``) is unreachable
    # from the registry, so the rescue ladder needs to SEE it to gate a rung on
    # it. Same discipline: tiered here, deliberately NOT in ``LEGIBILITY_KINDS``
    # (the floor baseline stays byte-stable).
    #
    # #129: HARD (was SOFT), in step with the scorer
    # (``pair_classify.ANNOTATION_OVER_ANNOTATION_TIER``). The SR-3598 human
    # ballot detected the kind on 3 of 3 one-defect pairs, the pre-registered
    # "re-tier up" signal for a soft kind. The rung's SR-919 soft/cosmetic guard
    # (``registry_rescue._RESCUE_GUARD_POLICY``) is unchanged.
    "annotation_over_annotation": "hard",
    # SR-1813 — the SEVERE half of the kind above, split off it because one kind
    # name was spanning a 20× severity range and this table maps a kind to a
    # tier STATICALLY: two captions' drawn glyph bands substantially
    # superimposed, so the reader gets one merged token ("C100k4", "1001kuF").
    # HARD, matching the tier the scorer gives it — this table must never
    # disagree with the scorer about a kind it names.
    #
    # Deliberately in NEITHER ``LEGIBILITY_KINDS`` NOR ``RESCUE_KINDS``, the
    # SR-1870 discipline, so the entry is declared but INERT:
    #
    # * Not in LEGIBILITY_KINDS: the population is 4 on the 101 routine
    #   goldens (adp5052, crystal_damping_r, tps546c23, tps7h4012) and adp5052
    #   is one of the floor's 33 enrolled fixtures, so enrolling the kind would
    #   bless a rise rather than ratchet one. The cause is named and unowned —
    #   ``serialize._annotation_overrides`` escapes colliding captions per PART
    #   with no global de-confliction, so two escapees land on each other
    #   (SR-1813). Enrolment belongs with that fix.
    # * Not in RESCUE_KINDS: ``registry_rescue._final_frame_legibility`` is an
    #   EMISSION-deciding path. It scores through ``diagnose(...,
    #   ink_overlaps=False)`` and the promotion is behind
    #   ``detect_ink_overlaps``, so the rescue still sees every one of these as
    #   a SOFT ``annotation_over_annotation`` and its tier_lex is unchanged.
    #   Adding the kind here would be the only way to move emission, and there
    #   is no measurement that asks for it.
    "annotation_stack_illegible": "hard",
    # SR-1870 — the benign half of the caption ruler: a wire crossing a caption's
    # glyph band PERPENDICULAR to its reading axis (one character column). SOFT,
    # matching the tier the scorer has given it since SR-1802 — this table must
    # never disagree with the scorer about a kind it names.
    #
    # Deliberately in NEITHER ``LEGIBILITY_KINDS`` NOR ``RESCUE_KINDS``, so the
    # entry is INERT today (both call sites filter their counts on one of those
    # sets). It is here so the mapping is declared rather than discovered the
    # next time somebody enrols the kind, and so ``tier_lex`` can never silently
    # score it 0 if they do.
    #
    # Not in LEGIBILITY_KINDS: that set is "pure readability failures" ratcheted
    # toward zero, and this is not one — SR-1802's SVG-ink oracle found 11 of 18
    # carry NO shared ink at all and the renders read them perfectly (a line
    # between two characters: "10|0nF"). Enrolling a 39 %-precision predicate in
    # a zero-ratcheted floor is the SR-1705 shape; it is exactly what put four
    # benign crossings into the hard tier when SR-1870 adopted the ruler in the
    # EYEBALL lens, which is the lens this module measures through.
    #
    # Not in RESCUE_KINDS, and this one is load-bearing rather than tidy:
    # ``registry_rescue._final_frame_legibility`` filters on RESCUE_KINDS and is
    # an EMISSION-deciding path (it scores the final frame through ``diagnose``).
    # Keeping the kind out restores the rescue ladder's pre-SR-1870 view of these
    # grazes — it could not see them while the caption ruler was off in both
    # lenses — so the ladder cannot start trading real geometry to clear a graze
    # the reader cannot see.
    "wire_crosses_annotation_band": "soft",
    # #443 — a foreign body / caption / net name in an IC's pin-name strip. SOFT,
    # the tier the scorer gives it (``sch.pin_label_strip.TIER``). Declared and
    # INERT, the SR-1870 discipline: in neither ``LEGIBILITY_KINDS`` (29 of the 101
    # routine goldens carried it when it was priced, so enrolment would bless the
    # population rather than ratchet it) nor ``RESCUE_KINDS`` (the rescue's
    # ``diagnose(..., ink_overlaps=False)`` frame does not price it, by design).
    "pin_label_strip_intrusion": "soft",
}

# SR-325 — the kinds the LEGIBILITY-RESCUE ladder measures: the floor set PLUS the two
# body-overlap kinds that have their own rescue rungs but must stay OUT of the floor
# baseline (see KIND_TIER note above). The rescue's ``_final_frame_legibility`` filters
# on THIS set, not ``LEGIBILITY_KINDS``.
# SR-897 adds ``annotation_over_annotation`` on the same terms.
RESCUE_KINDS: frozenset[str] = LEGIBILITY_KINDS | frozenset({
    # label_over_label (SR-984) rode here explicitly until SR-985 floor-enrolled
    # it; it now arrives via LEGIBILITY_KINDS.
    # label_inside_body (SR-985 rung 1) rides here on the SR-325 terms — see the
    # KIND_TIER note.
    "power_glyph_on_body", "wire_on_body", "annotation_over_annotation",
    "label_inside_body"})


def tier_lex(counts: dict[str, int]) -> tuple[int, int, int]:
    """The (lethal, hard, soft) tier-total tuple for ``counts`` — the lexicographic
    metric the floor ratchets. Lower is better; tier order is strict (a lethal drop
    outranks any hard/soft rise)."""
    t = {"lethal": 0, "hard": 0, "soft": 0}
    for k, n in counts.items():
        tier = KIND_TIER.get(k)
        if tier:
            t[tier] += n
    return (t["lethal"], t["hard"], t["soft"])


def legibility_measure(spec: dict, combo: dict | None = None) -> tuple[bool, dict[str, int]]:
    """``(emitted_ok, per-kind counts)`` for the ``combo`` emit (``None`` = default combo).

    SR-589 — the two outcomes an empty count dict used to conflate are now separable.
    ``{}`` is the CORRECT answer for a fixture with no legibility defects left, and the
    floor exists to drive fixtures there; reporting that as "emit failed to
    serialize/score" both mis-diagnosed the fixture and capped the floor at 1. Six of
    the 33 enrolled fixtures had reached zero and were red on that message.

    ``emitted_ok`` is False only when the emit genuinely raised.
    """
    from silkroute.parts.authoring.pcb.spec_parse import parse_spec
    from silkroute.schematic.authoring.sch_gd.serialize import serialize_to_file

    from .corpus_render import diagnose
    from .emit_cache import cached_run_once
    try:
        res = cached_run_once(spec, combo)
        circuit = parse_spec(spec, strict=False)
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "cand.kicad_sch"
            serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4",
                              hide_placeholder_pin_numbers=True,
                              # SR-1025: the de-stack's outward-ring rung is a
                              # ship-frame-only cosmetic; the floor gates the
                              # shipped emit, so it asks for it like pierce_clear.
                              destack_escape_rings=True,
                              # SR-126 enrollment: the floor gates the SHIPPED emit,
                              # so it has to carry the final-emit pierce-CLEAR actor
                              # that build_sch now ships. Without this the floor
                              # scores a frame no user receives and keeps reporting
                              # pierces the artifact no longer has (SR-305's lmr33630).
                              pierce_clear=True,
                              driven_power_nets=getattr(res, "driven_power_nets", None))
            diag = diagnose(out, circuit)
    except Exception:
        return False, {}
    counts: dict[str, int] = {}
    for v in diag.get("violations", []):
        k = v.get("kind")
        if k in LEGIBILITY_KINDS:
            counts[k] = counts.get(k, 0) + 1
    return True, counts


def legibility_counts(spec: dict, combo: dict | None = None) -> dict[str, int]:
    """Per-kind count of :data:`LEGIBILITY_KINDS` in the ``combo`` emit (``None`` = default combo).

    Thin wrapper over :func:`legibility_measure` for the A/B callers that compare two
    combos and only need the counts. A gate that must tell a CLEAN emit from a FAILED
    one — the floor — has to use :func:`legibility_measure`; ``{}`` alone cannot say
    which happened (SR-589).
    """
    return legibility_measure(spec, combo)[1]


def legibility_total(counts: dict[str, int]) -> int:
    """Total legibility-defect count (the scalar the floor ratchets toward zero)."""
    return sum(counts.values())


def regressions(baseline: dict[str, int], current: dict[str, int]) -> dict[str, tuple[int, int]]:
    """Per-TIER-lexicographic gate (user decision 2026-06-29). The build REGRESSED iff
    its ``(lethal, hard, soft)`` tier tuple is lexicographically GREATER than the
    baseline's — i.e. it got less legible at the highest tier that changed. A lethal
    drop that raises a lower tier is NOT a regression (the intended L2 un-rake trade).

    Returns the offending ``{tier: (baseline_total, current_total)}`` for the tiers at
    and above the first that rose (empty ⇒ the floor holds), so the failure message
    pinpoints which tier breached."""
    bl = tier_lex(baseline)
    cu = tier_lex(current)
    if cu <= bl:
        return {}
    names = ("lethal", "hard", "soft")
    out: dict[str, tuple[int, int]] = {}
    # report the first tier (highest priority) that differs adversely
    for i, name in enumerate(names):
        if cu[i] != bl[i]:
            out[name] = (bl[i], cu[i])
            break
    return out


#: SR-2035: a part's own Reference/Value over its OWN body, >= this many mm², on
#: the obstacle-pool parser's box — the same threshold and measure as
#: ``test_shipped_goldens_rarely_draw_a_caption_over_its_own_part``.
OWN_BODY_CAPTION_MM2 = 0.5


def own_body_captions(sch_path: Path) -> int:
    """How many captions ``sch_path`` draws over their own part's body.

    Every scorer lens exempts own-body annotation by design (``boundary_score``:
    "symbol-library defaults sit at the body edge"), which is why SR-1742 needed
    its own corpus gate. This is that gate's measure, single-sourced for the
    selector (SR-2035)."""
    from silkroute.schematic.authoring.sch.obstacle_pool import Kind
    from silkroute.schematic.authoring.sch.obstacle_pool_parser import build_pool_from_sch
    obs = list(build_pool_from_sch(sch_path).iter_obstacles())
    bodies = {o.uuid: o for o in obs if o.kind is Kind.BODY}
    n = 0
    for o in obs:
        if o.kind is not Kind.FREE_TEXT or "/prop/" not in o.uuid:
            continue
        b = bodies.get(o.uuid.rsplit("/prop/", 1)[0])
        if b is None:
            continue
        a = (max(0.0, min(o.bbox[2], b.bbox[2]) - max(o.bbox[0], b.bbox[0]))
             * max(0.0, min(o.bbox[3], b.bbox[3]) - max(o.bbox[1], b.bbox[1])))
        if a >= OWN_BODY_CAPTION_MM2:
            n += 1
    return n


def own_body_captions_of(res) -> int | None:
    """:func:`own_body_captions` of the sheet ``res`` ships
    (``golden._serialize``). ``None`` when it cannot be serialized or measured.
    Serializes a DEEP COPY: the ship frame's ``relocate_crossing_stubs`` mutates
    geometry in place, and the caller's ``res`` may be a shared memo entry."""
    import copy

    from .golden import _serialize
    try:
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "ship.kicad_sch"
            out.write_text(_serialize(copy.deepcopy(res)))
            return own_body_captions(out)
    except Exception:
        return None


def shipped_own_body_captions(spec: dict, combo: dict | None = None) -> int | None:
    """:func:`own_body_captions_of` the full-default build of ``combo`` — the
    sheet the golden records for it. ``None`` when the emit cannot be built or
    measured (``cached_run_once`` hands back a shared entry, hence the copy
    :func:`own_body_captions_of` takes)."""
    from .emit_cache import cached_run_once
    try:
        res = cached_run_once(spec, combo)
    except Exception:
        return None
    return own_body_captions_of(res)
