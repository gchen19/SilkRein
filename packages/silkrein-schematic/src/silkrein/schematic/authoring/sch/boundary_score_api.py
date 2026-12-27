"""The public reading surface: the overlay / visual-short / wire-body kind groups and their
violation and count helpers, the pin-text trims, and ``score_schematic``.

Split out of :mod:`boundary_score` (SR-1978); re-exported there.
"""
from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from .boundary_score_attach import (
    _dcdc_loop_nets_from_spec,
    _detect_divider_floaters,
    _pin_nets_from_spec,
    _spec_get,
    derive_critical_attachments,
    pin_xy_from_pool,
)
from .boundary_score_model import (
    DEFAULT_COSMETIC_AREA_THRESHOLD_MM2,
    BoundaryScore,
    CriticalAttach,
    ViolationKind,
    _overlap_area,
)
from .boundary_score_pool import (
    score_pool,
)
from .boundary_score_sheet import (
    sheet_rect_from_sch,
)
from .obstacle_pool import Kind, ObstaclePool

# --- Visual-short family (H0, 2026-06-06) -------------------------------------
# "Visual shorts" are geometry a human reads as a connection KiCad never makes
# (no junction node ⇒ ERC is blind). Two kinds:
#   * OVERLAY: a power glyph / stub / wire drawn over foreign-net geometry
#     (``WIRE_OVER_POWER_GLYPH`` / ``POWER_GLYPH_ON_BODY`` / ``INTER_NET_WIRE_OVERLAP``)
#     — surfaced only when ``score_schematic(..., detect_overlay_short=True)``.
#   * CROSSING: two DIFFERENT-net wire interiors crossing without a junction
#     (``INTER_NET_WIRE_CROSSING``; incl. wire × power-symbol stub since stubs
#     serialize as wires) — different-net only; ``SAME_NET_WIRE_CROSSING`` is NOT a
#     short and is excluded.
#     ⚠ SR-1699: the crossing member is a LEGIBILITY term, not a short (its tier is
#     SOFT — see :func:`_wire_crossing_verdict`). It stays here because the guards
#     count crossings as clutter to avoid, which is unchanged.
# This is the SINGLE measure every gate consults (selector, cleanup guards, emit-
# block) so they can never disagree — the anti-Goodhart lesson. See
# design/sch_gd_visual_short_lethal_hardening_scope_2026-06-06.md.
OVERLAY_SHORT_KINDS = (
    ViolationKind.WIRE_OVER_POWER_GLYPH,
    ViolationKind.POWER_GLYPH_ON_BODY,
    ViolationKind.INTER_NET_WIRE_OVERLAP,
    # SR-280 (2026-07-20): folded in once the corpus debt reached 0. A cross-net
    # power-glyph stack is the same visual short as the three above — it just
    # took longer to drive to zero, and until it did it was gated by a ratcheted
    # floor instead (see the enum comment). Measured blast radius: of 67 of the
    # 70 corpus fixtures, exactly ONE (four_sided_chip) changes its selected
    # lever combo, and it changes to a STRICTLY better frame — lex
    # (0,0,11,7) -> (0,0,10,2) with the overlap going 1 -> 0, so the selector now
    # PREVENTS the short instead of leaning on the SR-102 rescue rung to repair it.
    ViolationKind.INTER_NET_POWER_SYMBOL_OVERLAP,
)
VISUAL_SHORT_KINDS = OVERLAY_SHORT_KINDS + (ViolationKind.INTER_NET_WIRE_CROSSING,)

# Scope A (2026-06-08) — LETHAL "wire rides a component body" family. A wire drawn
# THROUGH a foreign component body (``WIRE_THROUGH_BODY``) reads as a connection
# KiCad never makes and visually cuts the part; a DIFFERENT-net wire×wire crossing
# (``INTER_NET_WIRE_CROSSING``) reads as a bonded node with no junction (ERC 0/0).
# Both escape the lethal gate today: WIRE_THROUGH_BODY is scored HARD and the
# crossing SOFT, and the in-process selector measured them over geometry.wires only
# (blind to power-symbol stubs). The emit-block (authoring._scan_lethal_wire_on_body)
# promotes them to a faithful build-time LETHAL refusal (own-connected-body EXEMPT
# via _wire_is_body_stub, same-net crossing EXCLUDED — net-exact). ``wire_on_body``
# (a wire RIDING a body edge >1mm) is the detect_wire_hygiene companion; the scorer's
# 0.3mm-inset interior test misses it, so the emit-block measures it off the faithful
# wire_hygiene detector. See design/sch_gd_scope_A_lethal_wire_hardening_2026-06-08.md.
WIRE_BODY_KINDS = (
    ViolationKind.WIRE_THROUGH_BODY,
    ViolationKind.INTER_NET_WIRE_CROSSING,
)


def wire_body_violations(score: "BoundaryScore") -> list:
    """Every ``WIRE_BODY_KINDS`` violation in ``score`` (any tier — robust to the
    crossing's SOFT tier and a future re-tier). The own-connected-body wire stub is
    already demoted to COSMETIC ``STRUCTURAL_PIN_LABEL`` by ``pair_classify`` (so
    WIRE_THROUGH_BODY here is foreign-body only — net-exact), and same-net crossings
    classify as ``SAME_NET_WIRE_CROSSING`` (excluded). The Scope-A emit-block reads
    this for the faithful build-time LETHAL refusal."""
    return [v for v in score.all() if v.kind in WIRE_BODY_KINDS]


def wire_body_counts(score: "BoundaryScore") -> tuple[int, int]:
    """``(wire_through_body, crossing)`` counts for the Scope-A lethal-wire family —
    the faithful, net-exact, own-body-exempt measure the emit-block gates on.
    ``wire_on_body`` (edge-ride) is measured separately off ``detect_wire_hygiene``
    (the scorer's interior test misses it)."""
    vs = wire_body_violations(score)
    wtb = sum(1 for v in vs if v.kind == ViolationKind.WIRE_THROUGH_BODY)
    crossing = sum(1 for v in vs if v.kind == ViolationKind.INTER_NET_WIRE_CROSSING)
    return wtb, crossing


def visual_short_violations(score: "BoundaryScore") -> list:
    """Every visual-short violation in ``score`` (any tier — robust to re-tiering).
    The overlay kinds are present only if the score was computed with
    ``detect_overlay_short=True``; the crossing kind is always emitted."""
    return [v for v in score.all() if v.kind in VISUAL_SHORT_KINDS]


def visual_short_counts(score: "BoundaryScore") -> tuple[int, int]:
    """``(overlay, crossing)`` counts for the visual-short family — the faithful
    measure the whole stack gates on. Caller must score with
    ``detect_overlay_short=True`` for the overlay half to be populated."""
    vs = visual_short_violations(score)
    overlay = sum(1 for v in vs if v.kind in OVERLAY_SHORT_KINDS)
    crossing = sum(1 for v in vs if v.kind == ViolationKind.INTER_NET_WIRE_CROSSING)
    return overlay, crossing


def _clamp_pin_text_to_tip(
    bbox: tuple[float, float, float, float], tip: tuple[float, float],
) -> tuple[float, float, float, float]:
    """Clamp a pin_text bbox's TIP-SIDE edge to the electrical pin tip.

    The parser pads the pin_text bbox ~half a glyph PAST the tip (perpendicular
    breathing room applied on the axis too), so the bbox covers a strip OUTWARD of
    the tip — empty space the connecting wire / net-label pad must occupy. Moving
    the tip-side edge in to the tip removes that overhang; the pin name itself is
    inboard and untouched. Pin axis = the longer bbox dimension; the tip-side is
    whichever end the tip coord is nearer."""
    x0, y0, x1, y1 = bbox
    tx, ty = tip
    # Clamp the tip-side edge to the tip, then pull it a hair further IN (past the
    # tip toward the body) so a wire that terminates AT the tip — its overlap bbox
    # padded ~0.05 mm perpendicular — doesn't graze the shared boundary and leave a
    # 0.0-0.03 mm² residual. The pin NAME glyphs render well inboard of the tip
    # (offset + the pin line), so this margin never eats into them.
    m = 0.12
    if (x1 - x0) >= (y1 - y0):                 # horizontal pin → axis is x
        if abs(tx - x1) <= abs(tx - x0):       # tip on the +x end
            x1 = min(x1, tx - m)
        else:                                  # tip on the -x end
            x0 = max(x0, tx + m)
    else:                                      # vertical pin → axis is y
        if abs(ty - y1) <= abs(ty - y0):
            y1 = min(y1, ty - m)
        else:
            y0 = max(y0, ty + m)
    return (x0, y0, x1, y1)


def _trim_pin_text_overhang(pool: ObstaclePool) -> None:
    """MEASUREMENT-only (``score_schematic(faithful_pin_text=True)``): clamp every
    PIN_TEXT bbox to its electrical pin tip, removing the tip-overhang phantom that
    makes legitimate tip-connecting wires + net-label pads score
    ``wire_over_pin_text`` / ``label_over_pin_text`` on empty space. Mutates the
    fresh per-call pool in place; the placer/refine pools (which drive emission via
    ``score_pool`` + the default-OFF ``score_schematic`` calls) are never trimmed,
    so emission stays byte-identical — this only makes the measured floors faithful."""
    import dataclasses
    tips = {t.uuid: t.anchor for t in pool.iter_kind(Kind.PIN_TIP)}
    for ob in list(pool.iter_kind(Kind.PIN_TEXT)):
        tip = tips.get(ob.uuid.replace("/pin/", "/pintip/"))
        if tip is None:
            continue
        nb = _clamp_pin_text_to_tip(ob.bbox, tip)
        if nb != ob.bbox:
            cx = ((nb[0] + nb[2]) / 2.0, (nb[1] + nb[3]) / 2.0)
            pool.update(dataclasses.replace(ob, bbox=nb, anchor=cx))


def _label_text_zone(lab) -> tuple[float, float, float, float]:
    """The label bbox MINUS its connection-pad strip: the half of the bbox on
    the TEXT side of the anchor (where glyph ink can actually be). Split axis
    and side follow the render truth (``bboxes_for_label_rotations``): rot
    0/180 are horizontal with justify left ⇒ text +X / right ⇒ −X; rot 90/270
    vertical with justify left ⇒ −Y / right ⇒ +Y."""
    x0, y0, x1, y1 = lab.bbox
    ax, ay = lab.anchor
    just = getattr(lab, "justify", "") or "left"
    if lab.rotation_deg % 360 in (0, 180):
        if just == "right":
            return (x0, y0, min(x1, ax), y1)
        return (max(x0, ax), y0, x1, y1)
    if just == "right":
        return (x0, max(y0, ay), x1, y1)
    return (x0, y0, x1, min(y1, ay))


def _own_pin_pad_only_label_pairs(pool: ObstaclePool) -> frozenset:
    """MEASUREMENT-only (SR-192 S3, ``faithful_pin_text=True``): the
    ``(pin_text_uuid, label_uuid)`` pairs whose overlap can only be the plain
    label's invisible ``LABEL_CONNECTION_PAD_MM`` strip on its OWN pin's text
    keepout — bookkeeping over the bare pin stub, zero glyph ink (verified
    104/104 pad-only on interf_u, 8/8 render crops clean —
    design/sch_gd_192_s3_padreach_analysis_2026-07-11.md).

    GEOMETRIC predicate, never an area signature (the same phantom is 2.27 mm²
    on pin-name zones but 0.93 mm² on pin-number zones):

      1. own-pin — the label anchors at that pin's tip (ε 0.05 mm; the census
         is exact-coincidence on all instances);
      2. pad-only — the label's TEXT zone (``_label_text_zone``) has zero
         intersection with the pin_text keepout, so any residual overlap is
         confined to the connection-pad strip behind the anchor.

    A FOREIGN pin_text under the pad stays flagged (the pad's resolver no-go
    purpose), as does any own-pin pair with real text-zone ink. Plain
    ``Kind.LABEL`` only: global/hier labels carry no wire-side pad. This is
    the residue ``_trim_pin_text_overhang`` left behind — the trim clamps the
    pin_text AT the tip, but the pad reaches past the tip back inboard."""
    _EPS = 0.05
    tips = [(t.anchor, t.uuid) for t in pool.iter_kind(Kind.PIN_TIP)]
    out: set[tuple[str, str]] = set()
    for lab in pool.iter_kind(Kind.LABEL):
        ax, ay = lab.anchor
        tz = _label_text_zone(lab)
        for (tx, ty), tuuid in tips:
            if abs(ax - tx) > _EPS or abs(ay - ty) > _EPS:
                continue
            # The pin's text keepouts: the NAME zone (``…/pin/<i>``) and, on
            # hidden-name placeholders, the NUMBER zone (``…/pinnum/<i>``,
            # ``model_pin_numbers``) — the same phantom fires on either.
            for own_uuid in (tuuid.replace("/pintip/", "/pin/"),
                             tuuid.replace("/pintip/", "/pinnum/")):
                pt = pool.get(own_uuid)
                if pt is None or pt.kind is not Kind.PIN_TEXT:
                    continue
                if _overlap_area(tz, pt.bbox) <= 0.0:
                    out.add((pt.uuid, lab.uuid))
    return frozenset(out)


def _hard_reporters(pool, spec, *, glyph_into_own_pin: bool, frame_through_body: bool,
                    wire_along_own_pin: bool, wire_through_lead: bool | None,
                    lead_through_label: bool) -> list:
    """The HARD reporter kinds ``score_schematic`` appends after the pairwise pass,
    in this order: SR-2059 glyph into its own pin, SR-2599 frame through a body,
    SR-2755 wire along its own pin, SR-3383 wire through a small part's lead
    (``None`` follows ``wire_through_lead.IN_SHIP_FRAMES``), #559 a two-pin part's
    lead through a label."""
    from . import wire_through_lead as _wtl
    out: list = []
    if glyph_into_own_pin:
        from .glyph_into_own_pin import detect_glyphs_into_own_pin
        out.extend(detect_glyphs_into_own_pin(pool))
    if frame_through_body:
        from .frame_through_body import detect_frame_through_body as _ftb
        out.extend(_ftb(pool))
    if wire_along_own_pin:
        from .wire_along_own_pin import detect_wires_along_own_pin
        out.extend(detect_wires_along_own_pin(pool))
    if _wtl.resolve(wire_through_lead):
        out.extend(_wtl.detect_wires_through_leads(pool, _pin_nets_from_spec(spec)))
    if lead_through_label:
        from .lead_through_label import detect_leads_through_labels
        out.extend(detect_leads_through_labels(pool))
    return out


def _wtt_resolve_ship(flag):
    from .wire_through_text import resolve_ship
    return resolve_ship(flag)


def score_schematic(
    sch_path: Path,
    *,
    cosmetic_area_threshold_mm2: float = DEFAULT_COSMETIC_AREA_THRESHOLD_MM2,
    spec=None,
    critical_attachments: Sequence[CriticalAttach] | None = None,
    detect_net_merge: bool = True,
    detect_net_merge_pins: bool = False,  # OPT-IN (SR-249): pin-tip coloring for
    # net_merge — see score_pool. Default OFF so every existing consumer's
    # lex is byte-identical; the wire-hygiene gates + report-only
    # validation/diagnose surfaces opt in.
    detect_net_merge_t_junctions: bool = False,  # OPT-IN (SR-1197): T-junction
    # connectivity for net_merge — see score_pool. Default OFF.
    detect_annotation_stack: bool = False,
    detect_wire_over_pin_stub: bool = True,
    detect_overlay_short: bool = True,  # SR-1536: production DEFAULT — see docstring.
    detect_wire_body_lethal: bool = True,
    detect_pin_text_pile: bool = False,
    detect_glyph_pierce: bool = False,
    detect_divider_floaters: bool = False,
    detect_unnamed_glyph_short: bool = False,  # SR-1626 reporter (eyeball lens only)
    detect_wire_detours: bool = False,  # SR-1605 reporter (eyeball lens only)
    detect_wire_across_flag: bool = False,  # SR-2036 reporter (eyeball lens only)
    detect_label_crossed_by_foreign_wire: bool = False,  # SR-2461 reporter (eyeball
    # lens only): a foreign wire across a plain label's text, perpendicular to it.
    detect_caption_crowding: bool = False,  # SR-2165 reporter (eyeball lens, ink frame only)
    detect_wire_through_caption: bool = False,  # OPT-IN (SR-1289): a wire
    # drawn THROUGH a part's caption — see score_pool. Default OFF.
    detect_text_eclipse: bool = True,  # SR-1559 (2026-09-11): production DEFAULT.
    # Different-net label×label eclipses classify HARD/LETHAL ``label_over_label``,
    # full-glyph text eclipses promote one tier, and a structural demotion is
    # revoked for a label that also collides with text. Was OPT-IN (SR-984) until the
    # SR-1553 calibration measured it against a blind vision judge: 57 pairs the judge
    # puts in the fix band (19 lethal) were priced SOFT here — different-net labels
    # printed on one wire end (tps59124 DRVL2/PGND2, EN2/TRIP2, VBST1/VIN_PWR;
    # tps65263 COMP1/COMP3) and net labels printed over drawn pin names (ltm4644
    # VIN1/VIN2 over VOUT2/VOUT3). The rule was right and only the reader lenses
    # could see it. ``score_pool`` keeps it OFF, and every scorer call reachable
    # from ``_run_once``/the selector pins it False, so EMISSION stays
    # byte-identical — adopting it in selection is SR-1548's lane.
    detect_ink_overlaps: bool = True,  # SR-1534/SR-1535/SR-1536: production DEFAULT —
    # price overlaps by ink (see score_pool, which keeps it OFF for the
    # in-memory refine passes so emission stays byte-identical).
    crossing_needs_junction: bool = False,  # SR-1699 OPT-IN reader rule (see
    # crossing_junction.py); OFF keeps the selection/emission frames' promotion.
    plain_crossing_soft: bool = False,  # #966 OPT-IN reader rule for a sheet the rule
    # layout drew (plain_crossing.py); no call of the search engine may turn it on.
    detect_outside_sheet: bool = False,  # OPT-IN (SR-279): price content past
    # the artifact's own (paper ...) page rect. Default OFF ⇒ every existing
    # consumer's lex is byte-identical; diagnose (the eyeball-truth superset)
    # opts in.
    pin_on_wire_connects: bool = True,  # SR-1793: a DOTTED pin tap is a connection (pin_tap.py)
    detect_unconnected_wire_endpoints: bool = True,  # SR-2156: production DEFAULT —
    # a wire END touching nothing is HARD ``unconnected_wire_endpoint`` (ERC's own
    # check, in-process; see unconnected_wire_endpoint.py). ``score_pool`` keeps it
    # OFF for the in-memory refine frames.
    detect_frame_through_body: bool = False,  # SR-2599 REPORTER: a subsystem frame's
    # border drawn through a symbol body is HARD ``frame_through_body``
    # (frame_through_body.py). ON in the eyeball lens, OFF here and in every
    # ``diagnose(..., ink_overlaps=False)`` frame — it reports and never decides.
    detect_glyph_into_own_pin: bool = False,  # SR-2015/SR-2059 REPORTER: a power glyph
    # drawn back along the pin it sits on is HARD ``power_glyph_into_own_pin``
    # (glyph_into_own_pin.py). ON in the eyeball lens, OFF here and in every
    # ``diagnose(..., ink_overlaps=False)`` frame — it reports and never decides.
    detect_split_wire_crossings: bool = False,  # SR-3140 REPORTER: a crossing with
    # one wire split AT the crossing point is SOFT ``split_wire_crossing``
    # (split_crossing.py). ON in the eyeball lens, OFF here and in every
    # ``diagnose(..., ink_overlaps=False)`` frame — it reports and never decides.
    detect_wire_along_own_pin: bool = False,  # SR-2755 REPORTER: a wire drawn back
    # along a part's pin line to its body edge is HARD ``wire_along_own_pin``
    # (wire_along_own_pin.py). ON in the eyeball lens, OFF here and in every
    # ``diagnose(..., ink_overlaps=False)`` frame — it reports and never decides.
    detect_wire_through_lead: bool | None = None,  # SR-3383 REPORTER: a foreign
    # wire across a small part's lead is HARD ``wire_through_lead``
    # (wire_through_lead.py). None follows ``wire_through_lead.IN_SHIP_FRAMES``
    # (OFF); the eyeball lens passes True.
    detect_lead_through_label: bool = False,  # #559 REPORTER: a two-pin part's lead
    # through a net label is HARD (lead_through_label.py). ON in the reader lenses.
    detect_pin_label_strip: bool = False,  # #443: a foreign body / caption / net
    # name in an IC's pin-name strip is ``pin_label_strip_intrusion``
    # (pin_label_strip.py). OFF here, so no scorer call inside emission moves; the
    # reader lenses pass True, and the selector's ``_serialized_lex`` passes
    # ``pin_label_strip.IN_SELECTION`` (OFF).
    detect_wire_through_text: bool | None = None,  # SR-3292: None follows
    # ``wire_through_text.IN_EVERY_FRAME`` (one rule for every frame).
    detect_label_struck_by_own_wire: bool = False,  # SR-2177 REPORTER: a label whose
    # text runs along its own wire / pin line is HARD ``label_struck_by_own_wire``
    # (label_struck_by_own_wire.py). ON in the eyeball lens
    # (``schematic_inspect.EYEBALL_SCORE_KWARGS``, ``corpus_render.diagnose``'s ink
    # frame); OFF here and in every ``diagnose(..., ink_overlaps=False)`` frame, so
    # selection, rescue, the ship guard and the floors are untouched. Measured
    # default-ON: 40 of 101 goldens gain it, 17 of 30 swept picks move, and one
    # (bus_with_third_consumer) moves to a pick whose SHIPPED sheet carries two
    # LETHAL inter_net_wire_overlap the selector's legacy frame (SR-628) cannot see.
    own_pin_tip_ends_clear_of_name: bool = False,  # SR-2840 READER LENS: a wire that
    # ENDS on a pin's own tip is not charged ``wire_over_pin_text`` for the 0.635 mm
    # the name's keepout overhangs that tip (see
    # ``boundary_score_wires.OWN_PIN_TIP_ENDS_CLEAR_OF_NAME``). OFF here, so every
    # scorer call inside emission (ship guards, ``_ship_frame_lex_cost``,
    # ``registry_frames``, ``label_justify_guard``) is unchanged and what ships is
    # byte-identical; the surfaces that READ a finished sheet pass True —
    # ``invariants.shipped_lex`` / ``score_schematic_lex`` (the floors), via
    # ``invariants.READER_LENS_KWARGS``. Measured ON in every frame instead: 34 of
    # 101 fixed-combo emits move and 6 swept picks ship a LETHAL/HARD their golden
    # does not have. It reports and never re-ranks.
    faithful_pin_text: bool = False,
    motif_segments: tuple = (),  # SR-3431: the wires a recognised motif drew, in
    # this sheet's frame (``sch_gd.motif_cost.motif_segments``); the
    # cross-cluster rule does not charge a wire lying on them. ``()`` = unchanged.
    drop_hidden_pin_names: bool | None = None,  # SR-692/SR-1290: the ONE faithful
    # behaviour an EMISSION-deciding gate may safely take, and since SR-1290 the
    # DEFAULT (see the docstring). Pass False for the pre-SR-1290 surface.
    ca_plan=None,
) -> BoundaryScore:
    """Convenience entry point: parse a ``.kicad_sch`` file into an
    :class:`ObstaclePool` and score it.

    For sheets in a multi-sheet project, call this once per sheet —
    cross-sheet bonded labels show up as :class:`Kind.GLOBAL_LABEL` /
    :class:`Kind.HIER_LABEL` on each sheet and the scorer's per-sheet
    pass catches local overlaps.

    Pass ``spec`` (a CircuitSpec or the ``{"parts", "nets"}`` dict) to also
    score critical-net proximity (decoupler / oscillator placement intent),
    or pass ``critical_attachments`` directly. Both default-absent so the
    base score is unchanged.

    THE CANONICAL LETHAL DEFINITION (Phase 4 unification, 2026-06-09).
    ``detect_net_merge`` / ``detect_wire_over_pin_stub`` /
    ``detect_wire_body_lethal`` default **ON** here so EVERY ``.kicad_sch``
    consumer of this entry point — the sch_gd lever-selector (via
    ``scoring._serialized_lex``), the scorecard (``scorecard._serialize_and_score``
    / ``hand_reference_metrics``), the build-time emit-block, and any bare
    inspector — sees ONE "lethal" surface:

      * ``detect_net_merge``        — two nets bonded on one wire component
        (coincidence ERC-merge) read as a LETHAL multiple-net short.
      * ``detect_wire_over_pin_stub``— a wire raking a >=3-pin IC's pin stub
        (the "wires on pins" rake) is the LETHAL it visually is, not unscored.
      * ``detect_wire_body_lethal`` — a wire cutting a FOREIGN body, or a
        different-net wire×wire crossing with no junction, reads as a
        connection KiCad never makes → LETHAL (was HARD / SOFT respectively).

    Before this, ``_serialized_lex`` opted these three in explicitly while the
    bare scorer did not, so "lethal" had two definitions and 7 corpus fixtures
    disagreed (``tests/test_cross_consumer_lethal.py``). They are now the shared
    default.

      * ``detect_overlay_short``     — SR-1536: ALSO default ON here since
        2026-09-07. It was the one LETHAL family (``POWER_GLYPH_ON_BODY`` /
        ``WIRE_OVER_POWER_GLYPH`` / ``INTER_NET_WIRE_OVERLAP`` /
        ``INTER_NET_POWER_SYMBOL_OVERLAP``) that only the corpus census
        (``corpus_render.diagnose``) turned on, so the selector, ``refine_region``
        and the MCP ``score_schematic`` optimised a frame blind to the one
        ERC-invisible visual short. The corpus ships 0 of them in the production
        frame (the sch_gd emit-block refuses them), so the flip prices future
        candidates rather than moving shipped lex — the SR-1458 lesson (a scorer
        change is a selection change) was paid by re-emitting the corpus
        through the gate, see the SR-1534/SR-1535/SR-1536 commit.

    The lower-level :func:`score_pool` keeps these flags **default-OFF**: its
    in-memory refine-pass callers (legibility / power-glyph refine, the honest
    area oracle) score a pool that is NOT a serialized artifact, and flipping
    them there would perturb refine acceptance → emission. This file-based entry
    point is the single canonical artifact-lethal surface; ``score_pool`` is the
    primitive. Pass ``detect_*=False`` explicitly only when a caller genuinely
    needs the legacy (pre-Phase-4) surface — none in the package does today.
    """
    from .obstacle_pool_parser import build_pool_from_sch
    # SR-692: ``drop_hidden_pin_names`` is separable from the other three faithful
    # behaviours and it is the only one an EMISSION-deciding gate may take. The
    # other three (model_pin_numbers, the overhang trim, the SR-192 S3 exemptions)
    # are documented MEASUREMENT-only precisely so emission stays byte-identical;
    # enabling them inside a gate that decides what to emit moves the selector.
    # Dropping never-rendered pin names does not model MORE ink, it stops
    # modelling ink the sheet does not contain — a gate scoring against phantom
    # pin text judges its own output against a sheet nobody receives.
    # SR-1290 flipped the default from "follow faithful_pin_text" to ON. Measured
    # on the 101-fixture corpus in the ship frame: 672 of 1102 SOFT (61 %) were
    # a keepout for pin-name text no symbol draws, and dropping them moved
    # LETHAL/HARD on ZERO fixtures. The three MEASUREMENT-only behaviours above
    # stay behind faithful_pin_text; only this one is now default.
    # Pass ``drop_hidden_pin_names=False`` for the pre-SR-1290 surface.
    if drop_hidden_pin_names is None:
        drop_hidden_pin_names = True
    pool = build_pool_from_sch(sch_path, drop_hidden_pin_names=drop_hidden_pin_names,
                               model_pin_numbers=faithful_pin_text)
    pool.motif_segments = tuple(motif_segments or ())   # SR-3431
    exempt_pairs = None
    if faithful_pin_text:
        _trim_pin_text_overhang(pool)
        # SR-192 S3: computed AFTER the trim (the untrimmed tip-overhang would
        # spuriously intersect the text zone). Measurement path only — the
        # refine/selection pools never see this, so emit is byte-identical.
        exempt_pairs = _own_pin_pad_only_label_pairs(pool)
    if critical_attachments is None and spec is not None:
        parts = _spec_get(spec, "parts", []) or []
        nets = _spec_get(spec, "nets", []) or []
        # ``ca_plan`` (S5.3, SR-197): callers that score many candidates of one
        # spec (glue's hop-reroute _score_fn) pass the prebuilt spec plan;
        # None → derive builds it — byte-identical either way.
        critical_attachments = derive_critical_attachments(
            parts, nets, pin_xy_from_pool(pool), plan=ca_plan,
        )
    score = score_pool(
        pool, cosmetic_area_threshold_mm2=cosmetic_area_threshold_mm2,
        critical_attachments=critical_attachments,
        pin_nets=_pin_nets_from_spec(spec),
        dcdc_loop_nets=_dcdc_loop_nets_from_spec(spec),
        detect_net_merge=detect_net_merge,
        detect_net_merge_pins=detect_net_merge_pins,
        detect_net_merge_t_junctions=detect_net_merge_t_junctions,
        detect_annotation_stack=detect_annotation_stack,
        detect_wire_over_pin_stub=detect_wire_over_pin_stub,
        detect_overlay_short=detect_overlay_short,
        detect_wire_body_lethal=detect_wire_body_lethal,
        detect_pin_text_pile=detect_pin_text_pile,
        detect_glyph_pierce=detect_glyph_pierce,
        detect_wire_through_caption=detect_wire_through_caption,
        detect_text_eclipse=detect_text_eclipse,
        detect_ink_overlaps=detect_ink_overlaps,
        exempt_pin_text_label_pairs=exempt_pairs,
        sheet_rect=(sheet_rect_from_sch(sch_path) if detect_outside_sheet else None),
        detect_unconnected_wire_endpoints=detect_unconnected_wire_endpoints,
        detect_label_struck_by_own_wire=detect_label_struck_by_own_wire,
        detect_wire_through_text=_wtt_resolve_ship(detect_wire_through_text),
        own_pin_tip_ends_clear_of_name=own_pin_tip_ends_clear_of_name,
    )
    # Intent-legibility (spec-aware, OPT-IN, default OFF ⇒ emission path byte-identical):
    # a resistor divider drawn as separated floaters. Appended to SOFT after the pairwise
    # pass; ``lex_tuple`` recomputes live so the tier tuple reflects it.
    if detect_unnamed_glyph_short and detect_overlay_short and detect_ink_overlaps:
        from .unnamed_glyph_short import detect_unnamed_wire_glyph_shorts
        score.lethal.extend(detect_unnamed_wire_glyph_shorts(pool, _pin_nets_from_spec(spec)))
    if detect_wire_detours:
        from .wire_detour import detect_wire_detours as _detours
        score.soft.extend(_detours(pool))
    if detect_wire_across_flag:
        from .wire_across_flag import detect_wires_across_flags
        score.soft.extend(detect_wires_across_flags(
            pool, cosmetic_area_threshold_mm2=cosmetic_area_threshold_mm2,
            detect_ink_overlaps=detect_ink_overlaps))
    if detect_label_crossed_by_foreign_wire:
        from .label_crossed_by_foreign_wire import detect_labels_crossed_by_foreign_wire
        score.soft.extend(detect_labels_crossed_by_foreign_wire(pool))
    if detect_caption_crowding and detect_ink_overlaps:
        from .caption_crowding import detect_caption_crowding as _crowding
        score.soft.extend(_crowding(pool))
    if detect_divider_floaters:
        score.soft.extend(_detect_divider_floaters(pool, spec))
    score.hard.extend(_hard_reporters(
        pool, spec, glyph_into_own_pin=detect_glyph_into_own_pin,
        frame_through_body=detect_frame_through_body,
        wire_along_own_pin=detect_wire_along_own_pin,
        wire_through_lead=detect_wire_through_lead,
        lead_through_label=detect_lead_through_label))
    if detect_pin_label_strip:
        from .pin_label_strip import detect_strip_intrusions
        for v in detect_strip_intrusions(pool):
            score.append(v)
    if detect_split_wire_crossings:
        from .split_crossing import detect_split_wire_crossings as _split
        for v in _split(pool, _pin_nets_from_spec(spec), _dcdc_loop_nets_from_spec(spec)):
            score.append(v)
    if pin_on_wire_connects:
        from .pin_tap import replace_wire_through_pin
        replace_wire_through_pin(score, pool, _pin_nets_from_spec(spec))
    if crossing_needs_junction:
        from .crossing_junction import demote_junction_free_crossings
        demote_junction_free_crossings(score, pool)
    if plain_crossing_soft:
        from .plain_crossing import soften_plain_crossings
        soften_plain_crossings(score, pool)
    return score
