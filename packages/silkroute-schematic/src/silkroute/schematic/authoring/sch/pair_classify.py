"""Per-pair-kind classifiers for the boundary scorer's pairwise scan (SR-1670).

``score_pool`` walks every pair of obstacles whose bboxes overlap and asks one
question of each: *what defect, if any, is this overlap?* That answer used to be
``boundary_score._classify_pair`` — one 950-line chain of ``if kinds == {…}``
branches with 18 keyword parameters, which no test could reach except through a
whole sheet. It is now one function per pair of obstacle kinds, each taking the
two obstacles, their overlap area and a :class:`PairContext`, so each rule can be
unit-tested on two hand-built obstacles.

The move is behaviour-preserving (SR-1670's characterization gate: the scorer's
full violation report, byte-identical, over the emitted corpus and every tracked
sheet under ten flag tiers). Two facts make the table a faithful replacement
for the chain:

* every branch of the chain was keyed on the pair's KIND SET alone (the one
  flag-gated key, WIRE × PIN_STUB, fell through to "no later branch matches",
  i.e. ``None`` — which its classifier now returns directly), and
* the keys are mutually exclusive once written out exactly
  (``test_pair_classify.py`` asserts it for every kind pair), so the chain's
  first-match ORDER never decided anything and a dict lookup is the same
  function.

The geometry helpers and calibration constants stay in :mod:`.boundary_score`
(the rest of the scorer uses them too); this module imports them, and
``score_pool`` imports this module inside the function, so there is no import
cycle at load time.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace

from .annotation_ink import (
    _ANNOTATION_STACK_ILLEGIBLE_MM2,
    _CAPTION_GLYPH_IN_BODY_HARD_MM2,
)
from .body_ink import label_ink_in_body, strip_label_ruler_mm2
from .boundary_score import (
    _ANNOTATION_OVERPRINT_HARD_MM2,
    _LABEL_KINDS,
    _OVERLAY_COLLINEAR_MIN_MM,
    _OWN_AXIS_GLYPH_INSIDE_BODY_HARD_MM2,
    _POWER_GLYPH_ON_ANNOTATION_GRAZE_MM2,
    _POWER_GLYPH_ON_LABEL_LETHAL_MM2,
    _STRIP_LABEL_OVERPRINT_HARD_MM2,
    _TEXT_ECLIPSE_LETHAL_FRACTION,
    _TEXT_ECLIPSE_PROMOTE_FRACTION,
    DEFAULT_COSMETIC_AREA_THRESHOLD_MM2,
    Tier,
    ViolationKind,
    _axis_aligned_segments_cross_interior,
    _bbox_eclipse_fraction,
    _both_in_dcdc_loop,
    _collinear_overlap_len,
    _cosmetic_graze,
    _glyph_on_own_net_pin_axis,
    _is_connector_style_body,
    _label_is_structural_for_body,
    _label_text_zone,
    _labels_share_wire_run,
    _overlap_area,
    _power_glyph_bonded_to_label,
    _power_glyph_box,
    _power_glyph_ink_box,
    _power_glyph_ink_rects,
    _power_name_text_zones,
    _seg_passes_through_point,
    _wire_crosses_pin_stub,
    _wire_crossing_verdict,
    _wire_endpoints,
    _wire_enters_bbox_interior,
    _wire_is_body_stub,
    _wire_rakes_compact_body_edge,
    _wire_terminates_at_pin,
)
from .caption_ruler import (
    _WIRE_CAPTION_TRAVERSAL_FRACTION,
    _wire_caption_traversal,
    _wire_strikes_through_caption,
)
from .glyph_pierce import (  # noqa: F401 — count_glyph_pierces is re-exported
    _glyph_pierce_hit,
    count_glyph_pierces,
    wire_clear_of_glyph_ink,
)
from .obstacle_pool import Kind, Obstacle, ObstaclePool
from .power_glyph_ink import pileup_verdict

Verdict = tuple[Tier, ViolationKind, str] | None


@dataclass(frozen=True)
class PairContext:
    """Everything a classifier reads besides the pair itself — fixed for one
    scan, so ``score_pool`` / ``IncrementalScorer`` build it once per pool
    instead of passing 18 keywords per pair. Fields and defaults are the old
    ``_classify_pair`` keywords; see ``score_pool`` for what each flag prices."""

    cosmetic_area_threshold_mm2: float
    pin_tip_anchors: frozenset[tuple[float, float]] = frozenset()
    pool: ObstaclePool | None = None
    pin_owning_body: dict[str, str] | None = None
    wire_nets_by_uuid: dict[str, frozenset[str]] | None = None
    wire_component_by_uuid: dict[str, object] | None = None
    body_nets: dict[str, frozenset[str]] | None = None
    dcdc_loop_wires: list[frozenset[str]] | None = None
    detect_annotation_stack: bool = False
    detect_wire_over_pin_stub: bool = False
    detect_overlay_short: bool = False
    detect_wire_body_lethal: bool = False
    detect_pin_text_pile: bool = False
    detect_glyph_pierce: bool = False
    detect_text_eclipse: bool = False
    detect_wire_through_caption: bool = False   # OPT-IN (SR-1289)
    pin_nets_by_pin: dict[str, str] | None = None  # SR-1536: "REF.PAD" → net
    detect_ink_overlaps: bool = False  # SR-1534/SR-1535/SR-1536 — see score_pool


def classify_pair(a: Obstacle, b: Obstacle, overlap_area: float,
                  ctx: PairContext) -> Verdict:
    """Classify one pairwise overlap. Returns ``(tier, kind, description)``
    or None if the pair is irrelevant.

    The sub-threshold (cosmetic-area) demotion is applied per-kind, not
    universally — wires are 1D and their bbox-overlap area is always
    small (the factory pads wires to ~0.1 mm thickness for the overlap
    machinery to work). A wire crossing a pin_text bbox produces
    ~0.2 mm² overlap area, which is sub-threshold but represents a
    real visual crossing, so wire-pair classifications skip the area
    demotion.

    Unclassified pairs — body × subsystem_region (regions are deliberately
    large), a pin stub against anything but a body or wire, and the like —
    have no entry in the table and return None.
    """
    rule = _DISPATCH.get(frozenset((a.kind, b.kind)))
    return rule(a, b, overlap_area, ctx) if rule is not None else None


# ---- HARD ----
def _wire_x_body(a: Obstacle, b: Obstacle, overlap_area: float,
                 ctx: PairContext) -> Verdict:
    pin_tip_anchors = ctx.pin_tip_anchors
    pool = ctx.pool
    pin_owning_body = ctx.pin_owning_body
    detect_wire_body_lethal = ctx.detect_wire_body_lethal
    wire, body = (a, b) if a.kind == Kind.WIRE_SEGMENT else (b, a)
    # Wire bbox is padded ~0.1 mm thick; an edge-graze produces
    # non-zero overlap area without a real interior crossing.
    # Use the segment-vs-shrunken-bbox check to discriminate.
    if not _wire_enters_bbox_interior(wire, body.bbox):
        # EDGE-RAKE (2026-06-28): a wire that runs collinear with a COMPACT
        # passive's body edge ACROSS its full span reads as "on the part" even
        # though it never enters the interior (the body edge sits exactly on a
        # pin row, so a wire routed there rakes it). That is a real visual
        # defect, not a corner tangent — flag it like a body cut. Restricted to
        # compact passives so wires legitimately routed beside a large IC /
        # connector stay cosmetic.
        if _wire_rakes_compact_body_edge(wire, body):
            # HARD, not LETHAL: a rake is a visual/legibility defect (a wire
            # lying along the part) but does NOT read as a phantom connection
            # the way an interior cut does — so it's a tier below the cut.
            return (
                Tier.HARD,
                ViolationKind.WIRE_THROUGH_BODY,
                f"wire '{wire.name}' rakes body '{body.name}' edge "
                f"(runs along the body across its span)",
            )
        return _cosmetic_graze(a, b, overlap_area)
    # Body-stub discriminator: see _wire_is_body_stub. Catches
    # both connector stub-into-body and pin-to-peer wires that
    # cross the IC body to reach a neighbor. Real interior
    # crossings (wire whose endpoints are pins of OTHER bodies)
    # stay HARD.
    if (pool is not None and pin_owning_body is not None
            and _wire_is_body_stub(
                wire, body, pool, pin_owning_body, pin_tip_anchors,
            )):
        return (
            Tier.COSMETIC,
            ViolationKind.STRUCTURAL_PIN_LABEL,
            f"wire '{wire.name}' is body '{body.name}'s own wiring "
            f"(structural — endpoint at one of its pins)",
        )
    return (
        # OPT-IN promotion (``detect_wire_body_lethal``, Scope-A finish 2026-06-08):
        # a wire cutting a foreign body reads as a connection KiCad never makes — a
        # LETHAL-class defect, not merely catastrophic-but-ERC-clean. The sch_gd
        # selector opts in (so it treats a body-cut as the lethal it is); the legacy
        # build_sch path leaves it HARD (default off ⇒ byte-identical).
        Tier.LETHAL if detect_wire_body_lethal else Tier.HARD,
        ViolationKind.WIRE_THROUGH_BODY,
        f"wire '{wire.name}' crosses body '{body.name}' interior "
        f"({overlap_area:.2f} mm²)",
    )


# ---- BODY × PIN_STUB: a FOREIGN part body sitting on a pin line ----
# BINARY HARD — any overlap of a foreign body with a chip's pin stub is a
# placement failure (the part is on the pins). The pin stub is named
# "<owner>.<pin>"; if the owner is THIS body it's the part's own pin (legit),
# so only a different owner counts. No area threshold — being on the pins is
# not a matter of degree.
def _body_x_pin_stub(a: Obstacle, b: Obstacle, overlap_area: float,
                     ctx: PairContext) -> Verdict:
    body, stub = (a, b) if a.kind == Kind.BODY else (b, a)
    # The body's name is its lib_id, not its ref, so match on the shared
    # symbol UUID: a pin stub is "<symbol_uuid>/pinstub/<i>" and the body is
    # "<symbol_uuid>". Same symbol → the part's OWN pin (legit).
    if stub.uuid.startswith(body.uuid + "/"):
        return None
    return (
        Tier.HARD,
        ViolationKind.BODY_OVER_FOREIGN_PIN,
        f"body '{body.name}' sits on pin '{stub.name}' (on the pin column)",
    )


# ---- WIRE_SEGMENT × PIN_STUB: a wire RAKING a foreign IC pin stub ----
# The "wires on pins" defect (user directive): a wire whose interior crosses a
# >=3-pin IC's pin STUB (body-edge..tip) — a collector bus routed down the pin
# column instead of beyond the tips. LETHAL. PIN_STUB exists only for >=3-pin
# parts, so this is scoped to real IC pin columns (gold = 0 on all 8). The wire
# connecting AT the tip is excluded (shares it as an endpoint).
#
# OPT-IN (``detect_wire_over_pin_stub``): the sch_gd authoring pipeline opts in
# (run_on_spec's cleanup gates + build_project's emit-block) where the motif /
# score-gated reroute drives it to 0; the broader suite (solar_charger via the
# legacy build_sch path, which has 4 un-fixed rakes) keeps the default OFF so a
# pre-existing rake there isn't promoted to a spurious LETHAL regression.
def _wire_x_pin_stub(a: Obstacle, b: Obstacle, overlap_area: float,
                     ctx: PairContext) -> Verdict:
    if not ctx.detect_wire_over_pin_stub:
        return None
    wire, stub = (a, b) if a.kind == Kind.WIRE_SEGMENT else (b, a)
    ep = _wire_endpoints(wire)
    if ep is None:
        return None
    if _wire_crosses_pin_stub(ep[0], ep[1], stub):
        return (
            Tier.LETHAL,
            ViolationKind.WIRE_OVER_PIN_STUB,
            f"wire '{wire.name}' rakes pin stub '{stub.name}' "
            f"(routed in the pin-stub band, not beyond the tip)",
        )
    return None


# ---- BODY × BODY: two parts physically overlapping ----
def _body_x_body(a: Obstacle, b: Obstacle, overlap_area: float,
                 ctx: PairContext) -> Verdict:
    cosmetic_area_threshold_mm2 = ctx.cosmetic_area_threshold_mm2
    if overlap_area < cosmetic_area_threshold_mm2:
        return _cosmetic_graze(a, b, overlap_area)
    return (
        Tier.HARD,
        ViolationKind.BODY_OVERLAP,
        f"body '{a.name}' overlaps body '{b.name}' "
        f"({overlap_area:.2f} mm²)",
    )


def _body_x_label(a: Obstacle, b: Obstacle, overlap_area: float,
                  ctx: PairContext) -> Verdict:
    cosmetic_area_threshold_mm2 = ctx.cosmetic_area_threshold_mm2
    pool = ctx.pool
    pin_owning_body = ctx.pin_owning_body
    detect_ink_overlaps = ctx.detect_ink_overlaps
    body, label = (a, b) if a.kind == Kind.BODY else (b, a)
    # SR-1535: price the label's TEXT ZONE, not its padded bbox. A plain
    # label's bbox carries a ``LABEL_CONNECTION_PAD_MM`` (2.54 mm) strip
    # behind the anchor — a keepout over the bare pin stub with no ink in
    # it (SR-192 S3). At a compact part's pin tip that strip reaches 1.27 mm
    # into the body bbox (1.68 mm² on every Device:R, 0.52 on a LED), and
    # the render shows nothing: rc_lowpass's hand-drawn V_IN sits entirely
    # left of R1 yet measured 1.68 mm² "inside" it. Only text-zone ink
    # counts (lmr33630: FB on R2 = pad-only, FB on R1 = 0.89 mm of text
    # printed over the body — the render agrees on both).
    ink = label_ink_in_body(label, body, overlap_area, detect_ink_overlaps)  # SR-1535/SR-2419
    if ink < cosmetic_area_threshold_mm2:
        return _cosmetic_graze(a, b, ink)
    # Structural-pin-label discriminator: the label is anchored
    # on the axis line of one of THIS body's pins, within stub
    # distance. Catches both J6/J5 connector labeling (direct
    # pin-tip OR stub-end placements) and rules out the R26 case
    # where a label anchored at the MCU's pin happens to extend
    # its text bbox through R26 — that label isn't on any of
    # R26's pin axes.
    #
    # SR-1535: the demotion is the CONNECTOR-STRIP idiom (the library draws
    # the pin labels inside a long-thin outline, so a label at the pin tip
    # necessarily lands in the bbox) and is gated on
    # ``_is_connector_style_body`` — its own stated rationale. It used to
    # fire for ANY body: lmr33630's FB label at R2's pin tip ran 1.68 mm²
    # of text INTO the 2.03 x 5.08 mm resistor and shipped COSMETIC.
    if (pool is not None and pin_owning_body is not None
            and (not detect_ink_overlaps
                 or _is_connector_style_body(body, by_name=True))
            and _label_is_structural_for_body(
                label, body, pool, pin_owning_body,
                exclude_pwr_pins=detect_ink_overlaps)):
        if not detect_ink_overlaps:
            return (
                Tier.COSMETIC,
                ViolationKind.STRUCTURAL_PIN_LABEL,
                f"{label.kind.value} '{label.name}' on body '{body.name}' "
                f"pin axis (structural — symbol places pin labels inside "
                f"the body outline)",
            )
        # SR-1552: the idiom explains WHY the label lands in the bbox, not
        # that the reader can read it. Under the ink frame ``ink`` is the
        # label's text zone over the strip, and the SR-1553 judge (116
        # ``structural_pin_label`` verdicts, all COSMETIC) put every one
        # of the 67 ``Connector*`` × label pairs in the soft band or
        # worse — "net label text runs into connector body outline" at
        # 0.93-2.90 mm², "label text drawn across connector body;
        # underscore lost in pin" from 4.00 up — while the op-amp / LED
        # glyph demotions (the own-net pin axis, below) were right 27 of
        # 28. Price the strip case by ink; the demotion no longer exists
        # for it.
        # #559: that boundary was judged on the 0.85-per-character zone, so it is
        # read on it; ``ink`` (the drawn width) is what the reader is told.
        if strip_label_ruler_mm2(label, body, overlap_area) >= _STRIP_LABEL_OVERPRINT_HARD_MM2:
            return (
                Tier.HARD,
                ViolationKind.LABEL_ON_CONNECTOR_STRIP,
                (f"{label.kind.value} '{label.name}' printed over "
                 f"connector strip '{body.name}' ({ink:.2f} mm² of text "
                 f"inside the outline)"),
            )
        return (
            Tier.SOFT,
            ViolationKind.LABEL_ON_CONNECTOR_STRIP,
            (f"{label.kind.value} '{label.name}' text enters connector "
             f"strip '{body.name}' ({ink:.2f} mm² inside the outline)"),
        )
    return (
        Tier.HARD,
        ViolationKind.LABEL_INSIDE_BODY,
        f"{label.kind.value} '{label.name}' overlaps body "
        f"'{body.name}' ({ink:.2f} mm² of text)",
    )


def _body_x_power_symbol(a: Obstacle, b: Obstacle, overlap_area: float,
                         ctx: PairContext) -> Verdict:
    cosmetic_area_threshold_mm2 = ctx.cosmetic_area_threshold_mm2
    pool = ctx.pool
    pin_owning_body = ctx.pin_owning_body
    body_nets = ctx.body_nets
    detect_overlay_short = ctx.detect_overlay_short
    pin_nets_by_pin = ctx.pin_nets_by_pin
    detect_ink_overlaps = ctx.detect_ink_overlaps
    body, pwr = (a, b) if a.kind == Kind.BODY else (b, a)
    # Net-intent exemption: a rail glyph drawn on a body that HAS a pin on the
    # glyph's OWN net is the marker at that part's own pin (e.g. a VOUT symbol
    # over the VOUT-side feedback resistor) — "reads as bonded to the part" is
    # the INTENDED bond, not a short. Only a glyph on a FOREIGN part is a visual
    # short. body_nets is spec-derived (empty spec-less → unchanged). When
    # exempt, fall through to the structural-pin-label / inside-body handling
    # below (same as the spec-less path), so the tier is unchanged from before
    # the overlay-short surface existed — never a LETHAL.
    # SR-1536: the COSMETIC exemption used to be "the body has SOME pin on
    # the glyph's net" — lmr33630's VCC glyph sat 8.23 + 4.61 mm² inside
    # U1's outline, 3.8 mm off its VCC pin's row and on top of the BOOT
    # label, and was exempt because U1.6 is VCC. Three tiers now:
    #   * on the axis of a pin of ITS OWN net (``_glyph_on_own_net_pin_axis``)
    #     — the marker at the part's own pin, the intended bond: COSMETIC;
    #   * on a body that carries the glyph's net on SOME pin but off that
    #     pin's axis — ink on the part, but "VCC bonded to the VCC cap" is
    #     not a misreading: HARD ``power_symbol_inside_body``
    #     (four_sided_chip's VCC flag hanging beside its own VCC cap);
    #   * on a FOREIGN compact body — the visual short: LETHAL.
    # When the pin's net is UNKNOWN (spec-less caller ⇒ ``pin_nets``
    # empty) the on-axis geometry alone still exempts, so a bare
    # ``score_schematic(path)`` does not LETHAL every GND-at-pin glyph.
    own_net = (body_nets is not None
               and pwr.name in body_nets.get(body.uuid, frozenset()))
    if not detect_ink_overlaps:
        return _body_x_power_symbol_legacy(a, b, overlap_area, ctx, body, pwr, own_net)
    own_axis = (pool is not None and pin_owning_body is not None
                and _glyph_on_own_net_pin_axis(
                    pwr, body, pool, pin_owning_body, pin_nets_by_pin))
    # Ink, not bbox: a power symbol's bbox carries its net-name text zone
    # on the far side of the glyph whether or not KiCad draws text there
    # (four_sided_chip: the VCC PWR_FLAG's bbox reached 1.34 mm² over its
    # own cap while the drawn arrow stops 0.7 mm short of the plates —
    # glyph box x body = 0.00 mm²). Measure the GLYPH box, as the
    # WIRE x POWER_SYMBOL rule already does; lmr33630's VCC arrow keeps
    # 4.59 mm² of glyph inside U1 and stays HARD.
    overlap_area = _overlap_area(_power_glyph_box(pwr), body.bbox)
    if overlap_area < cosmetic_area_threshold_mm2:
        return _cosmetic_graze(a, b, overlap_area)
    if own_axis:
        return _own_axis_glyph_in_body(pwr, body, overlap_area)
    # SR-1535: the connector-strip idiom (pins drawn inside a long-thin
    # outline) keeps the geometric demotion for a glyph on ANY of the
    # strip's own pin axes; a compact body does not.
    if (pool is not None and pin_owning_body is not None
            and _is_connector_style_body(body, by_name=True)
            and _label_is_structural_for_body(pwr, body, pool, pin_owning_body,
                                              exclude_pwr_pins=True)):
        return (
            Tier.COSMETIC,
            ViolationKind.STRUCTURAL_PIN_LABEL,
            f"power_symbol '{pwr.name}' on body '{body.name}' pin "
            f"axis (structural — power pin labeling)",
        )
    # Overlay short (production DEFAULT since SR-1536 via score_schematic;
    # score_pool's in-memory refine callers still opt in): a power glyph
    # sitting ON a COMPACT body off its own net's pin axis is a visual
    # short — the rail reads as bonded to the part. Connector-style
    # long-thin bodies (aspect >= 5) render pin labels inside the outline,
    # so a glyph there is the HARD inside-body case, never the short.
    if (detect_overlay_short and not own_net
            and not _is_connector_style_body(body, by_name=True)):
        return (
            Tier.LETHAL,
            ViolationKind.POWER_GLYPH_ON_BODY,
            (f"power_symbol '{pwr.name}' glyph overlaps body '{body.name}' "
             f"({overlap_area:.2f} mm²) — reads as the rail bonded to the part"),
        )
    return (
        Tier.HARD,
        ViolationKind.POWER_SYMBOL_INSIDE_BODY,
        f"power_symbol '{pwr.name}' overlaps body '{body.name}' "
        f"({overlap_area:.2f} mm²)",
    )



def _body_x_power_symbol_legacy(a: Obstacle, b: Obstacle, overlap_area: float,
                                ctx: PairContext, body: Obstacle, pwr: Obstacle,
                                own_net: bool) -> Verdict:
    """BODY × POWER_SYMBOL off the ink frame (``detect_ink_overlaps`` False)."""
    cosmetic_area_threshold_mm2 = ctx.cosmetic_area_threshold_mm2
    pool = ctx.pool
    pin_owning_body = ctx.pin_owning_body
    detect_overlay_short = ctx.detect_overlay_short
    # Legacy pricing (the refine primitive's frame): a glyph on a
    # compact foreign body is the LETHAL short when opted in; any glyph
    # on any body's pin axis (its own #PWR pin included) is structural.
    if (detect_overlay_short and not own_net
            and overlap_area >= cosmetic_area_threshold_mm2
            and not _is_connector_style_body(body)):
        return (
            Tier.LETHAL,
            ViolationKind.POWER_GLYPH_ON_BODY,
            (f"power_symbol '{pwr.name}' glyph overlaps body '{body.name}' "
             f"({overlap_area:.2f} mm²) — reads as the rail bonded to the part"),
        )
    if overlap_area < cosmetic_area_threshold_mm2:
        return _cosmetic_graze(a, b, overlap_area)
    if (pool is not None and pin_owning_body is not None
            and _label_is_structural_for_body(pwr, body, pool, pin_owning_body)):
        return (
            Tier.COSMETIC,
            ViolationKind.STRUCTURAL_PIN_LABEL,
            (f"power_symbol '{pwr.name}' on body '{body.name}' pin "
             f"axis (structural — power pin labeling)"),
        )
    return (
        Tier.HARD,
        ViolationKind.POWER_SYMBOL_INSIDE_BODY,
        (f"power_symbol '{pwr.name}' overlaps body '{body.name}' "
         f"({overlap_area:.2f} mm²)"),
    )


def _own_axis_glyph_in_body(pwr: Obstacle, body: Obstacle,
                            overlap_area: float) -> tuple[Tier, ViolationKind, str]:
    """A glyph on its own net's pin axis of ``body``, ``overlap_area`` of GLYPH
    box inside it (already past the graze threshold)."""
    # SR-1552: the own-net axis is the intended bond, not a licence to
    # draw the glyph inside the part — led_single_source's GND glyph
    # is drawn through the LED's emission arrows (4.71 mm² of glyph
    # box in the body), window_comparator's VREF sits inside R1
    # (3.60); the judge calls both hard, and every own-axis glyph it
    # calls none measures ≤ 1.96.
    if overlap_area >= _OWN_AXIS_GLYPH_INSIDE_BODY_HARD_MM2:
        return (
            Tier.HARD,
            ViolationKind.POWER_SYMBOL_INSIDE_BODY,
            (f"power_symbol '{pwr.name}' drawn inside body "
             f"'{body.name}' on its own net's pin axis "
             f"({overlap_area:.2f} mm² of glyph)"),
        )
    return (
        Tier.COSMETIC,
        ViolationKind.STRUCTURAL_PIN_LABEL,
        (f"power_symbol '{pwr.name}' on body '{body.name}' own-net pin "
         f"axis (structural — power pin labeling)"),
    )


# ---- FREE_TEXT × BODY (component annotation over foreign body) ----
# A FREE_TEXT obstacle representing a component's property text
# (Reference or Value) has uuid ``{sym_uuid}/prop/{kind}``. When
# such an annotation overlaps a different component's body, the
# two components are too close — the annotation belongs to one
# component but visually clashes with another. Same-component
# annotation-on-own-body is suppressed (the symbol library
# places the Reference text relative to its own body deliberately).
def _free_text_x_body(a: Obstacle, b: Obstacle, overlap_area: float,
                      ctx: PairContext) -> Verdict:
    cosmetic_area_threshold_mm2 = ctx.cosmetic_area_threshold_mm2
    free, body = (a, b) if a.kind == Kind.FREE_TEXT else (b, a)
    # Component property text uuids are `{sym_uuid}/prop/{kind}`.
    # Strip the suffix and compare to the body's uuid.
    free_sym_uuid = free.uuid.rsplit("/prop/", 1)[0]
    if free_sym_uuid == body.uuid:
        return None  # own-component: legit symbol library default
    # SR-1813: a symbol FIELD's caption is priced on the band its GLYPHS ink,
    # against its own threshold — see ``_CAPTION_GLYPH_IN_BODY_HARD_MM2``.
    band = free.glyph_ink_bbox if ctx.detect_ink_overlaps else None
    if band is not None:
        ink = _overlap_area(band, body.bbox)
        if ink < _CAPTION_GLYPH_IN_BODY_HARD_MM2:
            return _cosmetic_graze(a, b, ink)
        why = f"{ink:.3f} mm² of glyph band inside the part's footprint"
        return (
            Tier.HARD,
            ViolationKind.ANNOTATION_OVER_FOREIGN_BODY,
            f"annotation '{free.name}' is drawn inside body '{body.name}' ({why})",
        )
    if overlap_area < cosmetic_area_threshold_mm2:
        return _cosmetic_graze(a, b, overlap_area)
    # If the FREE_TEXT isn't a component-property annotation
    # (e.g. user-placed text via the (text …) form), still flag
    # — that's an authored annotation crashing into a body too.
    return (
        Tier.HARD,
        ViolationKind.ANNOTATION_OVER_FOREIGN_BODY,
        f"annotation '{free.name}' overlaps body '{body.name}' "
        f"({overlap_area:.2f} mm²)",
    )


# ---- the ink an annotation actually draws ----
# A FREE_TEXT obstacle's ``bbox`` is a KEEPOUT — "may something be placed here"
# — and two separate things make it bigger than the glyphs:
#   * a ``(text_box …)`` registers its whole bordered FRAME although the only
#     ink inside is the header block (``ink_bbox``, SR-1560);
#   * a symbol field's box is padded out past the stroke font's side bearings
#     and cap/descender band (``glyph_ink_bbox``, SR-1802).
# Any rule that asks "does this touch the text", as opposed to "may this go
# here", has to read the ink — SR-1705's lesson, that a keep-out box is not ink.
# Both fields are always a SUBSET of ``bbox``, so substituting either for
# ``bbox`` can only ever remove a finding, never invent one; ``None`` (every
# non-text kind, and a plain ``(text …)`` block, whose baseline band this repo
# has not measured) falls back to the bbox — the historical behaviour.
def _annotation_frame_zone(free: Obstacle) -> tuple[float, float, float, float]:
    """The ink inside a FRAME bbox — a ``(text_box …)``'s header block."""
    return free.ink_bbox or free.bbox


def _annotation_ink_zone(free: Obstacle) -> tuple[float, float, float, float]:
    """The drawn glyph band: the frame's ink, tightened to the stroke-font band
    when the obstacle is a symbol field whose bbox is a padded keepout."""
    return free.glyph_ink_bbox or free.ink_bbox or free.bbox


# ---- FREE_TEXT × FREE_TEXT (annotation over annotation) ----
# Two pieces of fixed text overlapping: a part's own Reference
# stacked on its Value (the "C5"+"100nF" → "C00nF" merge), two
# different parts' annotations colliding, or a subsystem-box TITLE
# crashing a part's refdes/value. Neither can move without losing
# its association, so the reader gets an unreadable mash-up. Gold
# never stacks annotation text (0 corpus-wide). Two FREE_TEXT
# obstacles collapse to a 1-element kind set, so this MUST precede
# the generic ``Kind.FREE_TEXT in kinds`` branch below (which keys
# on len(kinds)==2 and would otherwise let the pair fall through
# unscored — the historical scorer blindness this fixes).
#
# OPT-IN (``detect_annotation_stack``, the ``detect_net_merge`` idiom):
# when OFF the whole pair returns None — byte-identical to the historical
# fall-through, INCLUDING the sub-threshold case (which must NOT become a
# cosmetic graze when off, or the default cosmetic count would drift). The
# score-gated refine passes serialize with destack OFF and would otherwise
# chase the transient symbol-default stack the final emit splits; only the
# public consumers (schematic_inspect, the annotation-stack gate test) opt in.
#: #129 — a caption printed on another caption (below the merged-token
#: line): HARD, was SOFT. The SR-3598 human ballot saw it on 3 of 3 pairs.
#: ``legibility_floor.KIND_TIER`` and the SR-1464 self-stack repair
#: (``serialize_annotations``) read this tier. Re-picks: lt8640 and
#: opamp_noninverting, off real Reference-on-Value stacks; judged head on both.
ANNOTATION_OVER_ANNOTATION_TIER = Tier.HARD
#: #129 — except off the ink frame against a ``(text_box …)`` FRAME
#: (``ink_bbox`` set): its keepout is the whole box, so a caption inside a
#: subsystem frame reads as a stack with no ink touching (SR-1802). HARD there
#: re-picked diff_pair_mirror off its 'driver' title vs Cdrv (6.73 mm² of bbox,
#: none of ink) into a sheet a reader scores worse (ink (0,1,1,5) -> (0,3,2,2)).
ANNOTATION_OVER_FRAME_BBOX_TIER = Tier.SOFT


def _free_text_x_free_text(a: Obstacle, b: Obstacle, overlap_area: float,
                           ctx: PairContext) -> Verdict:
    cosmetic_area_threshold_mm2 = ctx.cosmetic_area_threshold_mm2
    detect_annotation_stack = ctx.detect_annotation_stack
    if not detect_annotation_stack:
        return None
    # SR-1802: price the stack on each side's INK FRAME, the way SR-1560's
    # ``label_over_annotation`` already does — and behind the same
    # ``detect_ink_overlaps`` switch, so every score_pool caller that opts into
    # the stack WITHOUT opting into ink pricing (the serialize refine passes and
    # the power-glyph refine, which run on geometry-built pools that register
    # subsystem title text_boxes too) is byte-identical.
    #
    # A ``(text_box …)`` registers its whole bordered FRAME as the keepout, and a
    # caption sitting inside that frame — which is where every subsystem's
    # captions sit, by construction — scored as a text-on-text mash. Measured on
    # the 101 routine goldens: 5 of the 14 SOFT ``annotation_over_annotation``
    # were a caption inside a subsystem frame whose glyphs are 3.5, 12.4, 14.8,
    # 46.4 and 65.9 mm away (SVG-ink oracle, ``design/data/sch_gd_1802/``).
    # Property text carries no ``ink_bbox``, so a real Reference-on-Value stack
    # is priced exactly as before: ``_overlap_area`` of the two bboxes is the
    # area the caller already passed.
    #
    # SR-1813: the frame zone is still a KEEPOUT for a symbol FIELD, whose own
    # glyph band ``label_geometry.glyph_ink_bbox`` measures — so the surviving
    # 9 were priced 1.04-4.17 mm² against 0.021-0.429 mm² of real ink, one kind
    # name spanning a 20× severity range. Priced on both sides' BANDS the 22
    # overlapping pairs separate cleanly into merged tokens, edge overlaps and
    # padding-only grazes; see ``_ANNOTATION_STACK_ILLEGIBLE_MM2`` for the
    # measurement and why the HARD line is the threshold already in hand.
    area = overlap_area
    if ctx.detect_ink_overlaps:
        area = _overlap_area(_annotation_ink_zone(a), _annotation_ink_zone(b))
        band = f"{area:.2f} mm² of glyph band"
        if area >= _ANNOTATION_STACK_ILLEGIBLE_MM2:
            return (
                Tier.HARD,
                ViolationKind.ANNOTATION_STACK_ILLEGIBLE,
                (f"annotations '{a.name}' and '{b.name}' are printed over "
                 f"each other ({band}) — they read as one merged token"),
            )
        if area < _CAPTION_GLYPH_IN_BODY_HARD_MM2:
            return _cosmetic_graze(a, b, area)
        # #129: HARD, not SOFT — see ``ANNOTATION_OVER_ANNOTATION_TIER``.
        return (
            ANNOTATION_OVER_ANNOTATION_TIER,
            ViolationKind.ANNOTATION_OVER_ANNOTATION,
            f"annotation '{a.name}' overlaps annotation '{b.name}' ({band})",
        )
    if area < cosmetic_area_threshold_mm2:
        return _cosmetic_graze(a, b, area)
    framed = a.ink_bbox is not None or b.ink_bbox is not None  # #129
    return (
        ANNOTATION_OVER_FRAME_BBOX_TIER if framed else ANNOTATION_OVER_ANNOTATION_TIER,
        ViolationKind.ANNOTATION_OVER_ANNOTATION,
        f"annotation '{a.name}' overlaps annotation '{b.name}' "
        f"({area:.2f} mm²)",
    )


# ---- FREE_TEXT × WIRE_SEGMENT (the caption ruler — opt-in) ----
def _wire_x_caption(free: Obstacle, wire: Obstacle, overlap_area: float) -> Verdict:
    """SR-1289's traversal verdict, with SR-1802's measured tiering.

    SR-1289: a WIRE over a caption is judged geometrically, BEFORE the area gate,
    because the area gate is unreachable for it (0.1 mm × 1.70 mm = 0.17 mm²
    against a 0.5 threshold; 0 of 230 corpus overlaps ever reached it). A
    centreline that spans the caption cuts the text in half. One that clips an
    edge is still a graze.

    SR-1802 measured that verdict against the drawn ink on the 101 routine
    goldens and split it in two. The traversal runs on the caption's GLYPH BAND,
    not its padded keepout (``_annotation_ink_zone``), and the tier follows
    whether the wire runs ALONG the reading axis — a strike-through the bbox
    ruler can see, 4 of 4 carrying real ink — or ACROSS it, one character column
    whose stroke-or-gap the ruler cannot resolve, 7 of 18. The unconditional
    HARD was the reason a false positive could not be demoted downstream; see
    :data:`_WIRE_CAPTION_TRAVERSAL_FRACTION`'s note.

    SR-1870 gave the two halves their own KINDS as well as their own tiers:
    ``label_over_annotation`` keeps the strike-through, the perpendicular case
    becomes ``wire_crosses_annotation_band``. Same tiers as SR-1802 left them —
    nothing about the lex moves — but the kind name is what downstream sets key
    on (``legibility_floor.LEGIBILITY_KINDS`` / ``RESCUE_KINDS``), and one name
    meaning two defects put four benign grazes into a hard-tier floor that is
    ratcheted at zero.

    Returns None when the traversal is short AND the area gate is not reached,
    so the caller falls through to its generic bbox verdict exactly as before.
    """
    crossed = _wire_caption_traversal(wire.bbox, _annotation_ink_zone(free))
    if crossed < _WIRE_CAPTION_TRAVERSAL_FRACTION:
        return None
    # A hand-drawn wire often carries no net name; "wire ''" reads as a bug in
    # the message rather than a defect on the sheet, so name it only when there
    # is a name.
    who = f"wire '{wire.name}'" if wire.name else "a wire"
    if _wire_strikes_through_caption(wire.bbox, free.rotation_deg):
        return (
            Tier.HARD,
            ViolationKind.LABEL_OVER_ANNOTATION,
            (f"{who} is drawn THROUGH annotation '{free.name}' "
             f"(strikes through {crossed * 100:.0f}% of its glyphs; "
             f"{overlap_area:.2f} mm²)"),
        )
    return (
        Tier.SOFT,
        # SR-1870: its OWN kind, not LABEL_OVER_ANNOTATION. Same tier as before —
        # this branch has reported SOFT since SR-1802 — but the two verdicts this
        # function returns are different defects, and the kind name is what the
        # legibility floor reads. See the enum's note.
        ViolationKind.WIRE_CROSSES_ANNOTATION_BAND,
        (f"{who} crosses annotation '{free.name}' at right angles "
         f"({crossed * 100:.0f}% of the glyph band, one character column; "
         f"{overlap_area:.2f} mm²)"),
    )


# ---- FREE_TEXT × LABEL / POWER_SYMBOL / WIRE_SEGMENT ----
# Component Reference/Value annotations (registered as FREE_TEXT
# named "[Reference] C7" etc.) live next to their body and can't
# be moved without losing the visual association. A net label or
# power symbol whose text bbox crashes through one of these is
# the "VBAT" + "C8" → "VBATB" mash-up case — readability failure
# the user must fix by moving the LABEL, not the annotation.
def _free_text_x_label_power_wire(a: Obstacle, b: Obstacle, overlap_area: float,
                                  ctx: PairContext) -> Verdict:
    kinds = frozenset((a.kind, b.kind))
    cosmetic_area_threshold_mm2 = ctx.cosmetic_area_threshold_mm2
    detect_wire_through_caption = ctx.detect_wire_through_caption
    detect_ink_overlaps = ctx.detect_ink_overlaps
    other_kind = next(k for k in kinds if k != Kind.FREE_TEXT)
    if detect_wire_through_caption and other_kind is Kind.WIRE_SEGMENT:
        free, other = (a, b) if a.kind == Kind.FREE_TEXT else (b, a)
        verdict = _wire_x_caption(free, other, overlap_area)
        if verdict is not None:
            return verdict
        if overlap_area < cosmetic_area_threshold_mm2:
            return _cosmetic_graze(a, b, overlap_area)
    elif detect_ink_overlaps and other_kind is not Kind.WIRE_SEGMENT:
        return _annotation_overprint_by_ink(a, b, ctx)
    elif overlap_area < cosmetic_area_threshold_mm2:
        return _cosmetic_graze(a, b, overlap_area)
    free, other = (a, b) if a.kind == Kind.FREE_TEXT else (b, a)
    return (
        Tier.HARD,
        ViolationKind.LABEL_OVER_ANNOTATION,
        f"{other.kind.value} '{other.name}' overlaps annotation "
        f"'{free.name}' ({overlap_area:.2f} mm²)",
    )


# ---- LABEL × WIRE_SEGMENT ----
# KiCad's connect-by-coord rule means a label whose anchor lands on
# a wire's interior bonds that wire to the label's net — silent
# merger if the wire and label are on different nets. Three sub-
# cases distinguished below:
#
#   - Same-net label-on-wire: legitimate (the label IS this wire's
#     net annotation). Skip / COSMETIC.
#   - Different-net, anchor on wire interior: LETHAL silent merge.
#   - Different-net, only text bbox overlaps (anchor elsewhere):
#     SOFT visual mess; no electrical impact. Below the area gate it is a
#     COSMETIC graze — unless the wire runs along the text through the ink
#     band (SR-2210, ink frame only), which is the same SOFT.
def _wire_x_label(a: Obstacle, b: Obstacle, overlap_area: float,
                  ctx: PairContext) -> Verdict:
    cosmetic_area_threshold_mm2 = ctx.cosmetic_area_threshold_mm2
    wire_nets_by_uuid = ctx.wire_nets_by_uuid
    wire = a if a.kind == Kind.WIRE_SEGMENT else b
    label = b if a.kind == Kind.WIRE_SEGMENT else a
    wire_nets = (
        wire_nets_by_uuid.get(wire.uuid, frozenset())
        if wire_nets_by_uuid is not None
        else frozenset()
    )
    # Same-net is legitimate (label is this wire's annotation).
    if label.name in wire_nets:
        return None
    # Different-net: check anchor placement.
    ep = _wire_endpoints(wire)
    if ep is not None and _seg_passes_through_point(
        ep[0], ep[1], label.anchor,
    ):
        return (
            Tier.LETHAL,
            ViolationKind.LABEL_ANCHOR_ON_FOREIGN_WIRE,
            f"{label.kind.value} '{label.name}' anchored on wire "
            f"interior — connect-by-coord silently merges wire "
            f"with {label.name!r}",
        )
    # Sub-threshold visual touch.
    if overlap_area < cosmetic_area_threshold_mm2:
        # SR-2210: unless the wire runs along the text. Its box is ~0.1 mm thick,
        # so a collinear run through the glyphs shares only ~0.1 mm x its length
        # with the label box — under the gate however much text it strikes.
        run = _foreign_run_through_text(wire, label, ep, wire_nets, ctx)
        if run is not None:
            covered, length = run
            nets = "/".join(sorted(wire_nets)) or "an unnamed net"
            return (
                Tier.SOFT,
                ViolationKind.LABEL_OVER_FOREIGN_WIRE,
                (f"{label.kind.value} '{label.name}' text drawn along a foreign "
                 f"wire of {nets}: struck through over {covered:.2f} of "
                 f"{length:.2f} mm"),
            )
        return _cosmetic_graze(a, b, overlap_area)
    return (
        Tier.SOFT,
        ViolationKind.LABEL_OVER_FOREIGN_WIRE,
        f"{label.kind.value} '{label.name}' text overlaps foreign "
        f"wire ({overlap_area:.2f} mm²)",
    )


def _foreign_run_through_text(wire: Obstacle, label: Obstacle, ep,
                              wire_nets: frozenset[str],
                              ctx: PairContext) -> tuple[float, float] | None:
    """SR-2210 — ``(covered, text_len)`` when the FOREIGN ``wire`` runs lengthwise
    through ``label``'s glyphs, else None.

    The geometry is SR-2177's struck-through test (``label_struck_by_own_wire.
    text_run``: parallel to the reading axis, centre line inside the kicad-cli
    ink band, along >= 0.5 mm and >= 25 % of the text span). SR-2177 prices an OWN
    wire there; ``_wire_x_label`` has already returned for an own wire, so the
    two can never price one wire twice.

    An INK measurement, so it follows ``detect_ink_overlaps``: ON in
    ``score_schematic``'s default and the eyeball lens, OFF in ``score_pool``'s
    in-memory refine frames and in the selector / emit frames
    (``scoring.SELECTOR_INK_RULER``, SR-1548) — emission and selection are
    untouched; adopting it there is SR-1548's lane with the rest of the ruler.

    A wire that is the stub of a rail glyph already priced on this label (the
    glyph's ``_power_symbol_x_label`` verdict is SOFT or worse, e.g. lt8640's
    LETHAL ``power_glyph_on_label`` GND on VIN) is that glyph's defect, reported
    once there."""
    if not ctx.detect_ink_overlaps or ep is None:
        return None
    from .label_struck_by_own_wire import text_run
    run = text_run(label, ep[0], ep[1])
    if run is None:
        return None
    if ctx.pool is not None:
        for pwr in ctx.pool.iter_kind(Kind.POWER_SYMBOL):
            if pwr.name not in wire_nets or pwr.name == label.name:
                continue
            area = _overlap_area(pwr.bbox, label.bbox)
            if area <= 0.0:
                continue
            v = _power_symbol_x_label(pwr, label, area, ctx)
            if v is not None and v[0] is not Tier.COSMETIC:
                return None
    return run


# ---- WIRE_SEGMENT × POWER_SYMBOL glyph (overlay short — opt-in) ----
# A foreign-net wire drawn across a power symbol's glyph (a VCC escape wire
# raking a GND flag) reads as a short the netlist doesn't have. The wire that
# legitimately TERMINATES at the power pin (endpoint == glyph anchor) is its
# own power connection, not a rake — excluded. Same-net wires grazing their own
# rail glyph are excluded too. Requires a real interior crossing (not a bbox
# edge-graze — the wire bbox is padded ~0.1 mm thick). Gold = 0 on all 8.
def _wire_x_power_symbol(a: Obstacle, b: Obstacle, overlap_area: float,
                         ctx: PairContext) -> Verdict:
    detect_glyph_pierce = ctx.detect_glyph_pierce
    wire, pwr = (a, b) if a.kind == Kind.WIRE_SEGMENT else (b, a)
    # ---- glyph PIERCE (opt-in; the declared-but-never-raised
    # WIRE_THROUGH_OWN_POWER_BODY finally gets its producer) ----
    # A wire may touch a power glyph ONLY at its anchor. A wire that
    # reaches the anchor THROUGH the glyph body (four_sided's lateral-pin
    # GND: the glyph is emitted facing DOWN while the pin faces sideways,
    # so the connection stub runs the full height of the triangle) renders
    # as a pierced glyph. Same-net is NOT exempt: the own-connection wire is
    # exactly the offender.
    #
    # The discriminator is PENETRATION into the body direction, not raw box
    # overlap. The anchor sits on a box EDGE; the filled triangle/arrow
    # occupies the box on the body side (anchor → box centre). A wire that
    # only grazes the anchor edge — crystal_rotated's horizontal GND
    # approach touches the apex, body hangs clear below — has run>0 but
    # pen≈0 and is NOT a pierce (the old box-overlap test over-fired on
    # these, ~70% of corpus hits). A wire that runs INTO the body (pen>MIN)
    # is the real defect.
    if detect_glyph_pierce:
        hit = _glyph_pierce_hit(wire, pwr, ink=ctx.detect_ink_overlaps)
        # SR-1939: a pierce by a wire PROVEN foreign (coloured, ink frame only, so
        # ranking frames never re-rank) is the LETHAL short; see the 1939 test.
        if hit is not None and ctx.detect_ink_overlaps and (
                ctx.wire_nets_by_uuid or {}).get(wire.uuid):
            foreign = _foreign_wire_over_glyph(wire, pwr, ctx)
            if foreign is not None:
                return foreign
        if hit is not None:
            run, pen = hit
            return (
                Tier.HARD,
                ViolationKind.WIRE_THROUGH_OWN_POWER_BODY,
                f"wire '{wire.name}' runs {run:.2f} mm through power "
                f"symbol '{pwr.name}' glyph body (penetrates {pen:.2f} mm "
                f"into the body; a wire may only touch the anchor, approach "
                f"from the pin side)",
            )
    return _foreign_wire_over_glyph(wire, pwr, ctx)


# ---- WIRE × WIRE ----
# Two wires crossing at non-junction interior coords. Same-net is
# rare (KiCad designs use a junction symbol at intentional
# crossings), but if it happens it's electrically fine — just
# missing the junction dot. Different-net crossings are valid
# KiCad geometry (the wires don't bond without a junction) but
# visually busy; flag SOFT.
def _wire_x_wire(a: Obstacle, b: Obstacle, overlap_area: float,
                 ctx: PairContext) -> Verdict:
    wire_nets_by_uuid = ctx.wire_nets_by_uuid
    wire_component_by_uuid = ctx.wire_component_by_uuid
    detect_overlay_short = ctx.detect_overlay_short
    ep_a = _wire_endpoints(a)
    ep_b = _wire_endpoints(b)
    if ep_a is None or ep_b is None:
        return None
    # Same endpoint coord → wires meet at a vertex (junction).
    a_coords = {(round(p[0], 3), round(p[1], 3)) for p in ep_a}
    b_coords = {(round(p[0], 3), round(p[1], 3)) for p in ep_b}
    if a_coords & b_coords:
        return None
    nets_a = (
        wire_nets_by_uuid.get(a.uuid, frozenset())
        if wire_nets_by_uuid is not None
        else frozenset()
    )
    nets_b = (
        wire_nets_by_uuid.get(b.uuid, frozenset())
        if wire_nets_by_uuid is not None
        else frozenset()
    )
    # SR-1458: "same net" is a fact about CONNECTIVITY, not about names. The
    # name sets above are the union-find components COLOURED by whatever
    # label / power symbol happens to sit on them — a net drawn purely as
    # wires (24 % of declared nets ship that way, SR-1001) colours EMPTY, so
    # ``nets_a & nets_b`` is empty for two segments of the very same wire
    # tree and the crossing was reported as "different nets" at LETHAL.
    # ecc83's only LETHAL was exactly this (heater net, no label, ERC 0).
    # The component root is the stronger fact: KiCad bonds wires at shared
    # endpoints, so one component IS one net whether or not it has a name.
    same_component = (
        wire_component_by_uuid is not None
        and a.uuid in wire_component_by_uuid
        and b.uuid in wire_component_by_uuid
        and wire_component_by_uuid[a.uuid] == wire_component_by_uuid[b.uuid]
    )
    same_net = bool(nets_a & nets_b) or same_component
    # Overlay short (opt-in): two DIFFERENT-net wires drawn collinearly on top
    # of each other (a shared span, not the junction vertex excluded above)
    # read as one bonded wire. Same-net collinear is a doubled wire (cosmetic).
    if detect_overlay_short and not same_net:
        if _collinear_overlap_len(
            ep_a[0], ep_a[1], ep_b[0], ep_b[1],
        ) > _OVERLAY_COLLINEAR_MIN_MM:
            return (
                Tier.LETHAL,
                ViolationKind.INTER_NET_WIRE_OVERLAP,
                "different-net wires drawn collinearly on top of each other "
                "(reads as a short — no junction)",
            )
    return _wire_crossing(a, b, ep_a, ep_b, same_net, ctx)


# ---- SOFT ----
# ---- PIN_TEXT × PIN_TEXT (the pin-name pile — opt-in) ----
# Two pin-name texts on top of each other: a fine-pitch package whose
# long generic names overrun the body center (four_sided's QFN16) or two
# facing parts' names colliding. Same-part pairs INCLUDED — that is the
# dominant case. detect_annotation_stack idiom: OFF returns None outright
# (no cosmetic-graze leak, default counts stay byte-identical).
def _pin_text_x_pin_text(a: Obstacle, b: Obstacle, overlap_area: float,
                         ctx: PairContext) -> Verdict:
    cosmetic_area_threshold_mm2 = ctx.cosmetic_area_threshold_mm2
    detect_pin_text_pile = ctx.detect_pin_text_pile
    if not detect_pin_text_pile:
        return None
    if overlap_area < cosmetic_area_threshold_mm2:
        return _cosmetic_graze(a, b, overlap_area)
    # NOTE deliberately NOT promoted by ``detect_text_eclipse`` (SR-984):
    # the pile class is a pre-existing opt-in surface with live corpus
    # carriers (debug_header_bdm26 ships a 63 % PA1/DSCLK pile), so its
    # re-tier is a separate policy decision — promoting here would flip
    # currently-green (0,0) gates on defects SR-984 didn't introduce.
    return (
        Tier.SOFT,
        ViolationKind.PIN_TEXT_OVER_PIN_TEXT,
        f"pin_text '{a.name}' overlaps pin_text '{b.name}' "
        f"({overlap_area:.2f} mm²) — names unreadable",
    )


def _pin_text_x_label(a: Obstacle, b: Obstacle, overlap_area: float,
                      ctx: PairContext) -> Verdict:
    cosmetic_area_threshold_mm2 = ctx.cosmetic_area_threshold_mm2
    detect_text_eclipse = ctx.detect_text_eclipse
    if overlap_area < cosmetic_area_threshold_mm2:
        return _cosmetic_graze(a, b, overlap_area)
    pin_text, label = (a, b) if a.kind == Kind.PIN_TEXT else (b, a)
    # Area-aware tiering (SR-984, opt-in): a full-glyph eclipse (the entire
    # pin name gone under a label) is not the same defect as a corner
    # graze — promote one tier when ≥50 % of either text is obscured.
    if detect_text_eclipse:
        # Deliberately the BBOX here, not the label's text zone (SR-1559
        # measured the zone variant and rejected it): the fraction divides by
        # the SMALLER of the two boxes, so trimming the label's pad strip
        # shrinks the denominator and promotes MORE — on the corpus it minted
        # 8 HARDs the vision judge calls none/soft (ltm4644 VIN1/VIN2/FB1/FB2
        # over their own pin names, tps61235 VIN), taking ltm4644 from 2 HARD
        # to 9. The label×label branch above does take the zone, where it
        # divides by a text box on both sides and the pad strip is pure
        # artifact. Re-basing this class is SR-1548/SR-1553 follow-up work.
        frac = _bbox_eclipse_fraction(a.bbox, b.bbox, overlap_area)
        if frac >= _TEXT_ECLIPSE_PROMOTE_FRACTION:
            return (
                Tier.HARD,
                ViolationKind.LABEL_OVER_PIN_TEXT,
                (f"{label.kind.value} '{label.name}' eclipses pin_text "
                 f"'{pin_text.name}' ({overlap_area:.2f} mm², {frac:.0%} "
                 f"of the smaller text obscured)"),
            )
    return (
        Tier.SOFT,
        ViolationKind.LABEL_OVER_PIN_TEXT,
        f"{label.kind.value} '{label.name}' overlaps pin_text "
        f"'{pin_text.name}' ({overlap_area:.2f} mm²)",
    )


def _pin_text_x_wire(a: Obstacle, b: Obstacle, overlap_area: float,
                     ctx: PairContext) -> Verdict:
    # Wire-pair: any overlap is a real crossing.
    wire, pin_text = (a, b) if a.kind == Kind.WIRE_SEGMENT else (b, a)
    return (
        Tier.SOFT,
        ViolationKind.WIRE_OVER_PIN_TEXT,
        f"wire '{wire.name}' crosses pin_text '{pin_text.name}' "
        f"({overlap_area:.2f} mm²)",
    )


def _label_x_label(a: Obstacle, b: Obstacle, overlap_area: float,
                   ctx: PairContext) -> Verdict:
    cosmetic_area_threshold_mm2 = ctx.cosmetic_area_threshold_mm2
    detect_text_eclipse = ctx.detect_text_eclipse
    detect_ink_overlaps = ctx.detect_ink_overlaps
    if overlap_area < cosmetic_area_threshold_mm2:
        return _cosmetic_graze(a, b, overlap_area)
    if a.name == b.name and not detect_ink_overlaps:
        return (
            Tier.COSMETIC,
            ViolationKind.SAME_NET_LABEL_OVERLAP,
            f"{a.kind.value} '{a.name}' overlaps {b.kind.value} "
            f"'{b.name}' (same net, {overlap_area:.2f} mm²)",
        )
    if a.name == b.name:
        return _same_net_label_overlap(a, b, ctx)
    # Text-eclipse surface (SR-984, opt-in): two DIFFERENT-net labels on top
    # of each other can be misread as the wrong net — HARD, promoted to
    # LETHAL when either text is mostly gone. Default OFF keeps the SOFT
    # kind below byte-identical for every emission-path caller.
    if detect_text_eclipse:
        return _different_net_label_eclipse(a, b, ctx)
    return (
        Tier.SOFT,
        ViolationKind.INTER_NET_LABEL_OVERLAP,
        f"{a.kind.value} '{a.name}' overlaps {b.kind.value} "
        f"'{b.name}' ({overlap_area:.2f} mm²)",
    )


# ---- POWER_SYMBOL × LABEL (SR-1547) ----
# A rail glyph drawn on a net label. Unpriced before SR-1547 — the pair table had
# every neighbour (BODY×LABEL, BODY×POWER_SYMBOL, LABEL×LABEL, WIRE×POWER_SYMBOL,
# POWER_SYMBOL×POWER_SYMBOL) but not this one — and the SR-1553 calibration ledger
# found 205 such pairs over the corpus + hand references, 29 judged LETHAL: a GND
# triangle drawn over "VIN" on the VIN pin row reads as GND tied to VIN. What the
# judge settled:
#   * price by INK, not bbox — 154 of the 205 are boxes-only (the glyph bbox
#     carries its net-name text zone, the plain label its 2.54 mm connection-pad
#     strip) and every one was judged "none". Glyph box × label text zone, the
#     two measures the BODY×POWER_SYMBOL and LABEL×LABEL rules already use —
#     the glyph box further clipped across the pin axis
#     (``_power_glyph_ink_box``: a long name widens the bbox; PWR_FLAG SR-1705).
#     Boxes-only stays UNPRICED: two drawings beside each other, not a collision
#     (a glyph apex on the labelled WIRE with no text contact is the
#     WIRE×POWER_SYMBOL rule's LETHAL, priced through that pair).
#   * a FOREIGN glyph drawn on the label text is the overlay-short family (it
#     reads as the rail on the label's net), not a label graze: LETHAL under
#     ``detect_overlay_short``, HARD otherwise. A glyph BONDED to the label's
#     net (same name, or its anchor on the label's wire run — the ground-sense
#     idiom) reads correctly and is a legibility defect only: SOFT, HARD once
#     half the label's text zone is under the glyph.
#   * below ``_POWER_GLYPH_ON_LABEL_LETHAL_MM2`` of ink the glyph TOUCHES a
#     letter rather than being drawn on the label (soft, both judges): SOFT
#     ``inter_net_label_overlap``.
# Behind ``detect_ink_overlaps`` like its siblings, so the selector and the
# in-memory refine frames are byte-identical (SR-1548 adopts the ruler there).
def _power_symbol_x_label(a: Obstacle, b: Obstacle, overlap_area: float,
                          ctx: PairContext) -> Verdict:
    cosmetic_area_threshold_mm2 = ctx.cosmetic_area_threshold_mm2
    pool = ctx.pool
    wire_nets_by_uuid = ctx.wire_nets_by_uuid
    detect_overlay_short = ctx.detect_overlay_short
    detect_ink_overlaps = ctx.detect_ink_overlaps
    if not detect_ink_overlaps:
        return None
    pwr, label = (a, b) if a.kind is Kind.POWER_SYMBOL else (b, a)
    zone = _label_text_zone(label) if label.kind is Kind.LABEL else label.bbox
    ink = sum(_overlap_area(r, zone) for r in _power_glyph_ink_rects(pwr, label))
    if ink <= 0.0:
        return None
    if ink < cosmetic_area_threshold_mm2:
        return _cosmetic_graze(a, b, ink)
    zone_area = max(0.0, zone[2] - zone[0]) * max(0.0, zone[3] - zone[1])
    frac = min(1.0, ink / zone_area) if zone_area > 0.0 else 0.0
    if _power_glyph_bonded_to_label(pwr, label, pool, wire_nets_by_uuid):
        return (
            Tier.HARD if frac >= _TEXT_ECLIPSE_PROMOTE_FRACTION else Tier.SOFT,
            ViolationKind.POWER_GLYPH_ON_OWN_NET_LABEL,
            (f"power_symbol '{pwr.name}' glyph drawn on its own net's "
             f"{label.kind.value} '{label.name}' ({ink:.2f} mm² of text, "
             f"{frac:.0%} of the label obscured)"),
        )
    if ink < _POWER_GLYPH_ON_LABEL_LETHAL_MM2:
        return (
            Tier.SOFT,
            ViolationKind.INTER_NET_LABEL_OVERLAP,
            (f"power_symbol '{pwr.name}' glyph touches {label.kind.value} "
             f"'{label.name}' text ({ink:.2f} mm², different nets)"),
        )
    return (
        Tier.LETHAL if detect_overlay_short else Tier.HARD,
        ViolationKind.POWER_GLYPH_ON_LABEL,
        (f"power_symbol '{pwr.name}' glyph drawn on {label.kind.value} "
         f"'{label.name}' ({ink:.2f} mm² of text, {frac:.0%} of the label "
         f"obscured) — reads as the {pwr.name} rail on net {label.name}"),
    )


# ---- COSMETIC: same-net power symbols ----
def _power_symbol_x_power_symbol(a: Obstacle, b: Obstacle, overlap_area: float,
                                 ctx: PairContext) -> Verdict:
    cosmetic_area_threshold_mm2 = ctx.cosmetic_area_threshold_mm2
    detect_overlay_short = ctx.detect_overlay_short
    # SR-2155: a same-net glyph from ANOTHER anchor drawn onto a PWR_FLAG, or over
    # a quarter of a glyph's ink, is a pileup, not a doubled marker — priced on
    # drawn ink, so it is checked before the bbox-area graze demotion.
    pileup = pileup_verdict(a, b) if a.name == b.name else None
    if pileup is not None:
        return (Tier.SOFT, ViolationKind.POWER_GLYPH_PILEUP, pileup)
    if overlap_area < cosmetic_area_threshold_mm2:
        return _cosmetic_graze(a, b, overlap_area)
    if a.name == b.name:
        return (
            Tier.COSMETIC,
            ViolationKind.SAME_NET_POWER_SYMBOL_OVERLAP,
            f"two power_symbols on net '{a.name}' overlap "
            f"({overlap_area:.2f} mm²)",
        )
    # Cross-net power-symbol glyph overlap (opt-in overlay short): a GND
    # triangle drawn on top of a +3V3 arrow reads as a rail-to-rail bond
    # KiCad never makes (no junction node ⇒ ERC 0/0) — a visual short of the
    # POWER_GLYPH_ON_BODY family, NOT a cosmetic label graze. Promote to its
    # own LETHAL kind when the caller opts in; the legacy/default path leaves
    # it SOFT INTER_NET_LABEL_OVERLAP (detect_overlay_short off ⇒ the
    # serialized production lex + selection stay byte-identical).
    if detect_overlay_short:
        return (
            Tier.LETHAL,
            ViolationKind.INTER_NET_POWER_SYMBOL_OVERLAP,
            f"power_symbol '{a.name}' glyph overlaps power_symbol "
            f"'{b.name}' (different nets, {overlap_area:.2f} mm²) — "
            f"reads as a rail-to-rail short",
        )
    return (
        Tier.SOFT,
        ViolationKind.INTER_NET_LABEL_OVERLAP,
        f"power_symbol '{a.name}' overlaps power_symbol "
        f"'{b.name}' (different nets, {overlap_area:.2f} mm²)",
    )



def _same_net_label_overlap(a: Obstacle, b: Obstacle, ctx: PairContext) -> Verdict:
    """Two same-net labels overlapping, priced by text-zone ink (the ink frame)."""
    cosmetic_area_threshold_mm2 = ctx.cosmetic_area_threshold_mm2
    pool = ctx.pool
    # Ink, not keepout: plain labels carry a 2.54 mm connection-pad
    # strip behind the anchor (see the BODY×LABEL rule); two same-net
    # labels at adjacent pins can overlap pad-on-text with no glyph
    # under it. Measure the text zones.
    za = _label_text_zone(a) if a.kind is Kind.LABEL else a.bbox
    zb = _label_text_zone(b) if b.kind is Kind.LABEL else b.bbox
    ink = _overlap_area(za, zb)
    if ink < cosmetic_area_threshold_mm2:
        return _cosmetic_graze(a, b, ink)
    # SR-1534: same net is why this is not a SHORT; it is not why the
    # text is legible. lmr33630 shipped two VOUT labels 1.27 mm apart
    # on one row — 10.22 mm² of a 12.5 mm² label, neither readable —
    # as COSMETIC, so no lever was ever selected for it. One label
    # ≥ 50 % gone is HARD at ``label_over_label``'s tier; a smaller
    # overlap is SOFT unless the two are collinear duplicates spaced
    # along ONE wire run (the redundancy-by-design the kind was named
    # for), which stays COSMETIC.
    frac = _bbox_eclipse_fraction(za, zb, ink)
    if frac >= _TEXT_ECLIPSE_PROMOTE_FRACTION:
        return (
            Tier.HARD,
            ViolationKind.LABEL_OVER_LABEL,
            (f"{a.kind.value} '{a.name}' overprints {b.kind.value} "
             f"'{b.name}' (same net, {ink:.2f} mm² of text, {frac:.0%} "
             f"of the smaller text obscured — unreadable)"),
        )
    collinear = pool is not None and _labels_share_wire_run(a, b, pool)
    return (
        Tier.COSMETIC if collinear else Tier.SOFT,
        ViolationKind.SAME_NET_LABEL_OVERLAP,
        f"{a.kind.value} '{a.name}' overlaps {b.kind.value} "
        f"'{b.name}' (same net, {ink:.2f} mm² of text"
        + (", collinear duplicates on one wire run)" if collinear else ")"),
    )


def _different_net_label_eclipse(a: Obstacle, b: Obstacle, ctx: PairContext) -> Verdict:
    """Two different-net labels overlapping under ``detect_text_eclipse`` (SR-984/SR-1571)."""
    cosmetic_area_threshold_mm2 = ctx.cosmetic_area_threshold_mm2
    # SR-1571: measure the TEXT ZONES, not the bboxes — the same ink rule
    # SR-1534 gave the same-net branch. A plain label carries a 2.54 mm
    # connection-pad strip behind its anchor with no glyph in it, so two
    # labels reading "VIN3   FB3" with a clear gap between the words
    # overlap as BOXES. Calibrated against the vision judge (SR-1553): the
    # pairs this clears are exactly that artifact — "adjacent labels
    # separated by a gap", "VOUT2 and FB1 separated by gap" — and pricing
    # the pad strip minted them as HARD. SR-1559 measured this and reverted
    # it because it is NOT emission-neutral: glue's SR-985 rung passes
    # ``detect_text_eclipse=bool(label_eclipse_slides)`` into that
    # lever's own accept gate, so the slide decision moves on the
    # fixtures enrolling it; SR-1571 is the lever re-record that lands it
    # (tps546c25 / tps546c23 goldens re-recorded, adjudicated on a
    # render). The label×PIN_TEXT branch above stays on the bbox on
    # merit — see the note there.
    za = _label_text_zone(a) if a.kind is Kind.LABEL else a.bbox
    zb = _label_text_zone(b) if b.kind is Kind.LABEL else b.bbox
    ink = _overlap_area(za, zb)
    if ink < cosmetic_area_threshold_mm2:
        return _cosmetic_graze(a, b, ink)
    frac = _bbox_eclipse_fraction(za, zb, ink)
    lethal = frac >= _TEXT_ECLIPSE_LETHAL_FRACTION
    return (
        Tier.LETHAL if lethal else Tier.HARD,
        ViolationKind.LABEL_OVER_LABEL,
        (f"{a.kind.value} '{a.name}' overlaps {b.kind.value} "
         f"'{b.name}' ({ink:.2f} mm² of text, {frac:.0%} of the "
         f"smaller text obscured)"
         + (" — reads as the wrong net" if lethal else "")),
    )


def _wire_crossing(a: Obstacle, b: Obstacle, ep_a, ep_b, same_net: bool,
                   ctx: PairContext) -> Verdict:
    """Two wires that are not an overlay short: tier an interior crossing, if any."""
    pool = ctx.pool
    dcdc_loop_wires = ctx.dcdc_loop_wires
    detect_wire_body_lethal = ctx.detect_wire_body_lethal
    cross = _axis_aligned_segments_cross_interior(
        ep_a[0], ep_a[1], ep_b[0], ep_b[1],
    )
    if cross is None:
        return None
    # The two wires' interiors cross at a non-endpoint coord.
    if same_net:
        return (
            Tier.COSMETIC,
            ViolationKind.SAME_NET_WIRE_CROSSING,
            f"same-net wires cross at {cross} without a junction",
        )
    # DCDC power-loop exemption: a crossing between two wires of the SAME converter's
    # power-stage loop (the cap/inductor connections to the switch / output node) is
    # inherent to a tight power loop and acceptable — NOT a visual short. Only crossings
    # (perpendicular, netlist-whole) are exempt; a collinear OVERLAY short above is a real
    # bond and stays lethal regardless.
    if _both_in_dcdc_loop(a.uuid, b.uuid, dcdc_loop_wires):
        return None
    return _wire_crossing_verdict(cross, pool, detect_wire_body_lethal)


def _foreign_wire_over_glyph(wire: Obstacle, pwr: Obstacle, ctx: PairContext) -> Verdict:
    """The overlay-short half of WIRE × POWER_SYMBOL: a foreign-net wire across the glyph."""
    detect_overlay_short = ctx.detect_overlay_short
    wire_nets_by_uuid = ctx.wire_nets_by_uuid
    detect_ink_overlaps = ctx.detect_ink_overlaps
    if not detect_overlay_short:  # __OV__
        return None
    if _wire_terminates_at_pin(wire, pwr.anchor):
        return None
    wire_nets = (
        wire_nets_by_uuid.get(wire.uuid, frozenset())
        if wire_nets_by_uuid is not None else frozenset()
    )
    if pwr.name and pwr.name in wire_nets:
        return None
    # SR-1536 (2026-09-07): an UNKNOWN net is not a DIFFERENT net — the SR-1458
    # lesson. A wire no label or glyph colours infers ``frozenset()``, and
    # with ``detect_overlay_short`` now the production default that read as
    # "foreign" on four hand-drawn references (ams1117 / lm2662 / lmr33630 /
    # lt3045 good_placement: ``wire ''`` 0.26-0.30 mm² across a GND glyph,
    # each a new LETHAL). Only a wire the sheet PROVES is on another net is
    # the short; an uncoloured one falls through unscored, as before.
    if detect_ink_overlaps and not wire_nets:
        return None
    # Measure against the GLYPH region only (not the net-name text beyond it) —
    # and, in the ink frame (SR-1954), against the ink the glyph DRAWS rather than
    # its keep-out box: 6 of the 70 LETHALs across the hand references (2 of 19
    # on the two heaviest) were a wire 0.10-1.14 mm clear of the drawn triangle
    # / arrow / diamond (``power_glyph_ink.wire_ink_clearance``). The ranking
    # frames keep the box (ink OFF), as SR-1547 / SR-1953 did.
    if not _wire_enters_bbox_interior(wire, _power_glyph_box(pwr)) or (
            detect_ink_overlaps and wire_clear_of_glyph_ink(wire, pwr)):
        return None
    return (
        Tier.LETHAL,
        ViolationKind.WIRE_OVER_POWER_GLYPH,
        f"wire '{wire.name}' drawn across power symbol '{pwr.name}' glyph "
        f"(reads as a short — foreign net, no junction)",
    )


def _annotation_overprint_by_ink(a: Obstacle, b: Obstacle, ctx: PairContext) -> Verdict:
    """FREE_TEXT × label / power symbol on the ink frame (SR-1560)."""
    cosmetic_area_threshold_mm2 = ctx.cosmetic_area_threshold_mm2
    # SR-1560: price by INK, not bbox. The flat HARD on any bbox
    # overlap disagreed with the vision judge on 66 of the 107
    # hand-reference pairs it priced: a bordered text box counted
    # as solid ink (a VCC arrow beside a group frame's header —
    # 7 of 7 judged none), a GND glyph's bbox reaching a value text
    # through its net-name text zone (17 none), and a value text
    # sharing a row edge with a label ("10k" on the top of
    # "VPULL" — readable, 28 soft). The ink of each side:
    #   * annotation — its ``ink_bbox`` when the bbox is a frame
    #     (a text_box's header line), else the bbox (property text
    #     is already sized to its glyph band);
    #   * plain label — its text zone (``_label_text_zone``, the
    #     connection-pad strip dropped); global/hier — the bbox;
    #   * power symbol — its glyph ink box (``_power_glyph_ink_box``)
    #     PLUS its net-name text zones: "22uF" crowding "VCC" is a
    #     text-on-text overprint with zero glyph contact.
    # Then tier by how much is overprinted, the label × label way,
    # instead of HARD at any area (see the constants' calibration).
    free, other = (a, b) if a.kind == Kind.FREE_TEXT else (b, a)
    free_zone = free.ink_bbox if free.ink_bbox is not None else free.bbox
    if other.kind is Kind.POWER_SYMBOL:
        zones = [_power_glyph_ink_box(other), *_power_name_text_zones(other)]
        ink = sum(_overlap_area(free_zone, z) for z in zones)
        if ink < _POWER_GLYPH_ON_ANNOTATION_GRAZE_MM2:
            return _cosmetic_graze(a, b, ink)
        # A glyph touching or crossing a value text leaves the text
        # readable and the rail unambiguous (a value is not a net):
        # SOFT. No judged pair (30) reads worse than that — a glyph
        # drawn THROUGH "TPS59124RGER" is "soft" both times.
        return (
            Tier.SOFT,
            ViolationKind.LABEL_OVER_ANNOTATION,
            (f"power_symbol '{other.name}' overlaps annotation "
             f"'{free.name}' ({ink:.2f} mm² of ink)"),
        )
    other_zone = (_label_text_zone(other) if other.kind is Kind.LABEL
                  else other.bbox)
    ink = _overlap_area(free_zone, other_zone)
    if ink < cosmetic_area_threshold_mm2:
        return _cosmetic_graze(a, b, ink)
    frac = _bbox_eclipse_fraction(free_zone, other_zone, ink)
    if ink >= _ANNOTATION_OVERPRINT_HARD_MM2:
        return (
            Tier.HARD,
            ViolationKind.LABEL_OVER_ANNOTATION,
            (f"{other.kind.value} '{other.name}' overprints annotation "
             f"'{free.name}' ({ink:.2f} mm² of text, {frac:.0%} of the "
             f"smaller text obscured)"),
        )
    return (
        Tier.SOFT,
        ViolationKind.LABEL_OVER_ANNOTATION,
        (f"{other.kind.value} '{other.name}' touches annotation "
         f"'{free.name}' ({ink:.2f} mm² of text, {frac:.0%} of the "
         f"smaller text obscured)"),
    )

# ---- dispatch -----------------------------------------------------------------
_LABELS = frozenset(_LABEL_KINDS)

# (key predicate over the pair's kind set, classifier), in the order the old
# chain tested them. The predicates are the chain's conditions written out
# exactly — where a branch only matched because the ones above it had not
# (the FREE_TEXT catch-all), the exclusion is spelled out — so no two match the
# same kind set (asserted in test_pair_classify.py) and the order is documentary.
_RULES: tuple[tuple[Callable[[frozenset], bool], Callable[..., Verdict]], ...] = (
    (lambda ks: ks == {Kind.WIRE_SEGMENT, Kind.BODY}, _wire_x_body),
    (lambda ks: ks == {Kind.BODY, Kind.PIN_STUB}, _body_x_pin_stub),
    (lambda ks: ks == {Kind.WIRE_SEGMENT, Kind.PIN_STUB}, _wire_x_pin_stub),
    (lambda ks: ks == {Kind.BODY}, _body_x_body),
    (lambda ks: Kind.BODY in ks and len(ks) == 2 and bool(ks & _LABELS), _body_x_label),
    (lambda ks: ks == {Kind.BODY, Kind.POWER_SYMBOL}, _body_x_power_symbol),
    (lambda ks: ks == {Kind.FREE_TEXT, Kind.BODY}, _free_text_x_body),
    (lambda ks: ks == {Kind.FREE_TEXT}, _free_text_x_free_text),
    (lambda ks: (Kind.FREE_TEXT in ks and len(ks) == 2
                 and (ks - {Kind.FREE_TEXT}) <= _LABELS | {Kind.POWER_SYMBOL,
                                                           Kind.WIRE_SEGMENT}),
     _free_text_x_label_power_wire),
    (lambda ks: Kind.WIRE_SEGMENT in ks and len(ks) == 2 and bool(ks & _LABELS),
     _wire_x_label),
    (lambda ks: ks == {Kind.WIRE_SEGMENT, Kind.POWER_SYMBOL}, _wire_x_power_symbol),
    (lambda ks: ks == {Kind.WIRE_SEGMENT}, _wire_x_wire),
    (lambda ks: ks == {Kind.PIN_TEXT}, _pin_text_x_pin_text),
    (lambda ks: Kind.PIN_TEXT in ks and len(ks) == 2 and bool(ks & _LABELS),
     _pin_text_x_label),
    (lambda ks: ks == {Kind.PIN_TEXT, Kind.WIRE_SEGMENT}, _pin_text_x_wire),
    (lambda ks: ks <= _LABELS, _label_x_label),
    (lambda ks: Kind.POWER_SYMBOL in ks and len(ks) == 2 and bool(ks & _LABELS),
     _power_symbol_x_label),
    (lambda ks: ks == {Kind.POWER_SYMBOL}, _power_symbol_x_power_symbol),
)


def _build_dispatch() -> dict[frozenset, Callable[..., Verdict]]:
    table: dict[frozenset, Callable[..., Verdict]] = {}
    for ka in Kind:
        for kb in Kind:
            ks = frozenset((ka, kb))
            for pred, rule in _RULES:
                if pred(ks):
                    table.setdefault(ks, rule)
                    break
    return table


_DISPATCH = _build_dispatch()


def has_classifier(kind_a: Kind, kind_b: Kind) -> bool:
    """False when :func:`classify_pair` returns None for every pair of these kinds."""
    return frozenset((kind_a, kind_b)) in _DISPATCH


# ---- SR-2166: the one ink kind the glyph-moving in-memory frames must not create ----
def count_power_glyph_on_label(pool: ObstaclePool) -> int:
    """Pairs ``_power_symbol_x_label`` classes ``power_glyph_on_label`` under the
    INK ruler — a foreign rail glyph drawn on a net label's text, which reads as
    that rail on the label's net (LETHAL in ``diagnose``).

    SR-2166: the in-memory frames that move glyphs — ``legibility_refine`` and the
    serializer's pierce-clear ``_GlyphPass`` — score with ``detect_ink_overlaps``
    OFF (``scoring.SELECTOR_INK_RULER``, SR-1548), where this pair is unpriced (the
    rule returns ``None``), so either could draw a GND glyph on a label for a gain
    it can see and ship a LETHAL it cannot. This prices
    that ONE kind with the production rule — same ink rects, text zone, bonding
    test and ``_POWER_GLYPH_ON_LABEL_LETHAL_MM2`` threshold — without turning
    the rest of the ruler on (that is SR-1548's re-rank, not this).

    The wire-net colouring the bonding test reads is built only when a pair
    needs it: an unbonded verdict from the colour-blind pass is re-checked with
    the real colouring, so the ground-sense idiom (a glyph on its own sense
    label's wire) stays bonded exactly as ``score_pool`` sees it."""
    glyphs = list(pool.iter_kind(Kind.POWER_SYMBOL))
    if not glyphs:
        return 0
    labels = [ob for k in _LABEL_KINDS for ob in pool.iter_kind(k)]
    pairs = []
    for g in glyphs:
        for lab in labels:
            if g.name == lab.name:          # bonded by name: never this kind
                continue
            area = _overlap_area(g.bbox, lab.bbox)
            if area > 0.0:
                pairs.append((g, lab, area))
    if not pairs:
        return 0
    ctx = PairContext(cosmetic_area_threshold_mm2=DEFAULT_COSMETIC_AREA_THRESHOLD_MM2,
                      pool=pool, detect_overlay_short=True, detect_ink_overlaps=True)
    hits = [(g, lab, area) for g, lab, area in pairs
            if _is_glyph_on_label(_power_symbol_x_label(g, lab, area, ctx))]
    if not hits:
        return 0
    from .boundary_score_wires import _build_wire_connectivity, _infer_wire_nets
    ctx = replace(ctx, wire_nets_by_uuid=_infer_wire_nets(
        pool, _build_wire_connectivity(pool)))
    return sum(1 for g, lab, area in hits
               if _is_glyph_on_label(_power_symbol_x_label(g, lab, area, ctx)))


def _is_glyph_on_label(verdict: Verdict) -> bool:
    return verdict is not None and verdict[1] is ViolationKind.POWER_GLYPH_ON_LABEL
