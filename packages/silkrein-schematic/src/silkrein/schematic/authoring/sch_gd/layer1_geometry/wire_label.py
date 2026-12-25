"""Unified wire-vs-label decision (migration Step 4).

Replaces TWO problems in the current code with ONE up-front decision:
  1. The fanout-only cascade at ``sch_writer.py:1884`` (``len(nodes)==2`` → wire,
     else label) — no distance or crossing awareness at classification time.
  2. The post-hoc give-up-to-label bail at ``sch_writer.py:3320`` — distance only
     re-enters *after* a wire is routed, discarding the work.

``classify_net`` decides once, from a single feature set, over the citable
triggers (design doc §1.5 — none of these are formal standards, so the thresholds
are tunable and want fitting to ``tests/datasets/hand_authored_references/``):

  - cross-sheet            → PORT  (hierarchical / global label)
  - power / ground net     → POWER (power symbols)
  - fanout > N (≈3)        → LABEL (a 4th wire at a node makes an ambiguous
                                    4-way junction; convention says ≤3 per node)
  - crosses a cluster      → LABEL unless the crossing is short + clean, reusing
                             the SAME ``cross_cluster.is_short_clean_crossing``
                             predicate the scorer/classifier unified on in Step 3
  - span over the long cap → LABEL (a wire that sprawls across the sheet)
  - else                   → WIRE

Every decision is (optionally) recorded into a :class:`Diagnostics` recorder with
the rule that fired, the features, a rationale, and the margins to each threshold
— so a wrong/fragile classification can be diagnosed after the fact.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Optional

from ...sch.cross_cluster import CROSS_CLUSTER_SHORT_MM, is_short_clean_crossing
from .._util import _BBox, _bbox_overlap_area, _snap_grid
from ..diagnostics import Diagnostics

# Phase 2: net-label geometry passes moved here from glue.py — the scorer-faithful
# label footprint + the R3 horizontalize pass + the EXP-4 anchor-slide. Used by
# glue._run_once. Occupancy/IR + the leaf geom helpers resolve to sch_gd modules.
from ..ir import Geometry, WireSeg
from ..occupancy import Occupancy as _Occupancy
from .port_label import _writes_same

_XY = tuple[float, float]


class NetRender(str, Enum):
    WIRE = "wire"
    LABEL = "label"
    POWER = "power"   # power/ground symbols
    PORT = "port"     # cross-sheet hierarchical/global label


@dataclass(frozen=True)
class WireLabelThresholds:
    """Tunable thresholds for the wire-vs-label decision.

    Initial values; calibrate against the hand-authored corpus (design doc
    Open Q 1). The cross-cluster short cap is deliberately shared with the
    Step-3 ``cross_cluster`` module rather than duplicated here.
    """

    max_wire_fanout: int = 3
    max_wire_span_mm: float = 80.0


DEFAULT_THRESHOLDS = WireLabelThresholds()


@dataclass
class NetFeatures:
    """Everything ``classify_net`` needs about one net, pre-computed.

    Keeping this a plain feature record (rather than reaching into the netgraph)
    makes the decision pure and unit-testable, and isolates the (later) job of
    assembling features from the graph + placement + plan.
    """

    name: str
    fanout: int
    is_power: bool = False
    is_cross_sheet: bool = False
    crosses_cluster: bool = False
    # Manhattan span of the connection in mm, if a geometry estimate exists.
    span_mm: Optional[float] = None
    # The two endpoints of a 2-pad connection, for the short-clean-crossing test.
    endpoints: Optional[tuple[_XY, _XY]] = None
    body_bboxes: tuple[tuple[float, float, float, float], ...] = field(default_factory=tuple)


def classify_net(
    features: NetFeatures,
    thresholds: WireLabelThresholds = DEFAULT_THRESHOLDS,
    diag: Optional[Diagnostics] = None,
) -> NetRender:
    """Decide how a net is drawn, once, from its features. Lower-cost choices
    (a clean local wire) win unless a rule forces a label/port/power.
    """
    f = features
    feat = {
        "fanout": f.fanout,
        "is_power": f.is_power,
        "is_cross_sheet": f.is_cross_sheet,
        "crosses_cluster": f.crosses_cluster,
        "span_mm": f.span_mm,
    }

    def decide(decision: NetRender, rule: str, rationale: str, margins=None) -> NetRender:
        if diag is not None:
            diag.record(
                component="wire_label",
                subject=f.name,
                decision=decision.value,
                rule=rule,
                rationale=rationale,
                features=feat,
                margins=margins or {},
            )
        return decision

    # 1. Cross-sheet connections are ports, not local wires.
    if f.is_cross_sheet:
        return decide(NetRender.PORT, "cross_sheet",
                      "net spans sheets → hierarchical/global port")

    # 2. Power/ground nets get power symbols (never long drawn rails).
    if f.is_power:
        return decide(NetRender.POWER, "power_net",
                      "power/ground net → power symbols at each consumer")

    # 2b. A single-pin net can't be a drawn wire (nothing to connect to) — it's a
    #     named interface stub, so emit a label (the pin becomes a named node).
    if f.fanout < 2:
        return decide(NetRender.LABEL, "single_pin_label",
                      "single-pin interface net → label (can't draw a wire)")

    # 3. High fanout → label. A 4th wire into a node makes an ambiguous 4-way
    #    junction; the ≤3-per-node convention pushes these to labels.
    if f.fanout > thresholds.max_wire_fanout:
        return decide(NetRender.LABEL, "fanout_over_max",
                      f"fanout {f.fanout} > {thresholds.max_wire_fanout} "
                      f"→ label (avoid ambiguous 4-way junctions)",
                      margins={"fanout": (f.fanout - thresholds.max_wire_fanout,
                                          thresholds.max_wire_fanout)})

    # 4. Cluster-boundary crossing: label unless SHORT + CLEAN (shared Step-3
    #    predicate). This subsumes the cross_cluster classifier's job.
    if f.crosses_cluster:
        if f.endpoints is not None:
            a, b = f.endpoints
            span = abs(a[0] - b[0]) + abs(a[1] - b[1])
            if is_short_clean_crossing(a, b, f.body_bboxes):
                return decide(NetRender.WIRE, "cross_cluster_short_clean",
                              "short, clean cross-cluster hop → wire",
                              margins={"span": (CROSS_CLUSTER_SHORT_MM - span,
                                                CROSS_CLUSTER_SHORT_MM)})
            return decide(NetRender.LABEL, "cross_cluster_long_or_dirty",
                          "cross-cluster crossing is long or body-crossing → label",
                          margins={"span": (CROSS_CLUSTER_SHORT_MM - span,
                                            CROSS_CLUSTER_SHORT_MM)})
        # No geometry to judge cleanliness → safe default is a label.
        return decide(NetRender.LABEL, "cross_cluster_no_geometry",
                      "crosses cluster boundary, geometry unknown → label (safe)")

    # 5. A wire that would sprawl across the sheet → label.
    if f.span_mm is not None and f.span_mm > thresholds.max_wire_span_mm:
        return decide(NetRender.LABEL, "span_over_max",
                      f"span {f.span_mm:.1f}mm > {thresholds.max_wire_span_mm}mm "
                      f"→ label (sprawling wire)",
                      margins={"span": (f.span_mm - thresholds.max_wire_span_mm,
                                        thresholds.max_wire_span_mm)})

    # 6. Default: a local, short, low-fanout connection is a drawn wire.
    margins = {}
    if f.span_mm is not None:
        margins["span"] = (thresholds.max_wire_span_mm - f.span_mm,
                           thresholds.max_wire_span_mm)
    return decide(NetRender.WIRE, "default_wire",
                  "local, short, low-fanout connection → wire", margins=margins)


# --- Phase 2: net-label geometry passes (moved verbatim from glue.py) ---------

def _label_bbox(net: str, anchor: _XY, rotation: int, justify: str = "left",
                hex_nets=()) -> _BBox:
    """Label render-footprint EXACTLY as the scorer reads it (the glyph's
    justify — SR-192 S0 — and the standard connection pad). Matches
    ``obstacle_pool_parser._register_label`` so a placement that clears here
    also clears in the scored file.

    SR-1293: that match was only true for PLAIN labels. The parser sizes a
    ``global_label``/``hier_label`` with its hex chevron; this hardcoded
    ``arrow_length_mm=0.0``, so a promoted label cleared here and collided
    there. ``hex_nets`` is ``Geometry.hex_label_nets``; empty ⇒ unchanged.
    """
    from ...sch.label_geometry import (
        LABEL_CONNECTION_PAD_MM,
        bboxes_for_label_rotations,
        label_glyph_metrics,
    )
    arrow, lateral = label_glyph_metrics(net, hex_nets)
    table = bboxes_for_label_rotations(
        net, anchor, font_size_mm=1.27, arrow_length_mm=arrow,
        lateral_mm=lateral,
        connection_pad_mm=LABEL_CONNECTION_PAD_MM, justify=justify or "left",
    )
    return table.get(int(rotation) % 360, table[0])


def _glyph_justify(lab) -> str:
    """The justify a LabelGlyph will serialize with (mirrors serialize.py's
    ``getattr(lab, "justify", "") or "left"``)."""
    return getattr(lab, "justify", "") or "left"


# HARD-generating obstacle kinds a slid label's TEXT FOOTPRINT must clear:
# part annotations (Reference/Value → label_over_annotation), subsystem titles
# (also scored as annotation), other power glyphs, other net labels. NOT body:
# a label's bbox grazing a body is not itself a scored HARD (opamp_inverter
# emits labels at pins whose text grazes the body with zero penalty), and
# treating it as one would needlessly rotate clean labels into a worse
# label_over_pin_text SOFT. Bodies are still avoided by the STUB segment (a stub
# must not cut through a foreign body).
_LABEL_HARD_KINDS = frozenset({"ann", "power", "label", "title"})
# Outward stub lengths to slide the anchor along the pin's outward axis.
_LABEL_SLIDE_MM = (0.0, 2.54, 5.08, 7.62, 10.16, 12.7)


def _horizontalize_net_labels(geometry: Geometry, ref_bboxes: dict,
                              diag: Optional[Diagnostics] = None,
                              pin_text_zones: Optional[list] = None,
                              only: list | None = None) -> int:
    """R3 (gold-validated 2026-05-31): force every net label to HORIZONTAL text
    (rotation 0 or 180). Gold never rotates a net label vertical (0 vertical
    across the 8-fixture corpus); ours seeded 90/270 on vertical pins, rendering
    the net name sideways — often straight through a part body (the SDA-over-R2
    defect).

    This is a LAST-ACTOR, ROTATION-ONLY pass: the anchor is FIXED (the label
    stays coincident with its wire endpoint → connectivity-safe, ERC-neutral) and
    no stub wire is appended. It runs AFTER every placement / routing / crossing-
    reroute pass precisely so it cannot cascade: forcing horizontality UPSTREAM
    (at rotation_for_label_outward + the slide/refine passes) was measured to
    perturb a cramped dual_ldo label, which the crossing-aware reroute — gated on
    the boundary lex tuple, which is blind to wire_through_body — then "fixed" by
    flipping a VIN_5V/VDD_1V8 elbow straight through a cap body (2 HARD
    wire_through_body). Deferring to a pure rotation at the very end leaves all
    upstream geometry byte-identical, so routing never sees the change.

    For each vertical label, pick the horizontal side (0 vs 180) whose render
    footprint overlaps the LEAST total area of foreign bodies / power glyphs /
    sibling labels; ties resolve to 0. Returns the number of labels flipped.

    Escape hatch (SR-107, 2026-07-11): R3's gold rule ("net labels are horizontal")
    holds whenever horizontal is NO WORSE — but the unconditional flip was
    measured rotating a slide-cleared vertical label INTO a 3.25 mm² body
    overlap on bjt_current_mirror (c0=c180=3.25 vs c90=0.00). Keep the vertical
    iff BOTH horizontal orientations land a strictly positive overlap the
    vertical avoids (``min(c0, c180) > c_keep and min(c0, c180) > 0``). A
    vertical that is merely TIED with horizontal still flips (gold's rule wins
    ties), so R3's validated behaviour is unchanged wherever horizontal is
    overlap-free or no worse.

    Fix 1b (SR-107, 2026-07-12): the GUARD comparison (and only the guard) uses an
    EXTENDED cost that adds overlap with ``pin_text_zones`` — the scorer-faithful
    per-pad pin-name text bboxes (``pin_text_zones_by_pad``) diagnose flags as
    ``label_over_pin_text``. Measured on instrumentation_amp: the original guard
    kept a vertical V+ whose text lands 2.27 mm² on a foreign pin's V+ text (a
    SOFT the obstacle cost is blind to) to dodge a sub-graze cosmetic body
    contact — a bad trade. With pin text in the guard's ledger the vertical's
    cost is no longer zero, so it flips like R3 always did. The rot-0-vs-180
    CHOICE keeps the original obstacle-only cost untouched (changing the choice
    cost would shift bytes on fixtures the guard never reaches).

    ``only`` names the labels to look at, for a pass that turned some after this one ran."""
    # SR-1293: promoted (global/hier) labels carry a hex chevron and are wider;
    # sizing them as plain let the rotate/slide search accept an anchor whose
    # real ink overlaps a neighbour. Empty ⇒ unchanged.
    _hex = getattr(geometry, "hex_label_nets", frozenset())
    from ..occupancy import power_symbol_bbox as _psb
    verticals = [lab for lab in (geometry.labels if only is None else only)
                 if int(round(lab.rotation)) % 360 in (90, 270)]
    if not verticals:
        return 0
    bodies = list(ref_bboxes.values())
    pwr: list[_BBox] = []
    for ps in geometry.power_symbols:
        try:
            pwr.append(_psb(ps.net,
                            ps.sym_at if ps.sym_at is not None else ps.at,
                            rotation=int(round(getattr(ps, "rotation", 0) or 0))))
        except Exception:
            pass
    flipped = 0
    for lab in verticals:
        was = int(round(lab.rotation)) % 360
        others = [_label_bbox(o.net, o.at, int(round(o.rotation)) % 360,
                              _glyph_justify(o), _hex)
                  for o in geometry.labels if o is not lab]
        obstacles = bodies + pwr + others

        def _cost(r: int) -> float:
            bb = _label_bbox(lab.net, lab.at, r, _glyph_justify(lab), _hex)
            return sum(_bbox_overlap_area(bb, ob) for ob in obstacles)

        def _pin_text_cost(r: int) -> float:
            # Fix 1b: pin-text overlap term for the GUARD ledger only.
            if not pin_text_zones:
                return 0.0
            bb = _label_bbox(lab.net, lab.at, r, hex_nets=_hex)
            return sum(_bbox_overlap_area(bb, tz) for tz in pin_text_zones)

        c0, c180 = _cost(0), _cost(180)
        # EXTENDED guard costs (obstacles + pin text). The flip CHOICE below
        # stays on the original c0/c180 — see the docstring (fix 1b).
        c0x, c180x = c0 + _pin_text_cost(0), c180 + _pin_text_cost(180)
        c_keepx = _cost(was) + _pin_text_cost(was)
        if min(c0x, c180x) > c_keepx and min(c0x, c180x) > 0:
            # Both horizontal sides overlap something the vertical clears —
            # flipping would MANUFACTURE an overlap (the bjt_current_mirror
            # IREF-into-Qout-body case). Keep the slide-cleared vertical.
            if diag is not None:
                diag.record(component="wire_hygiene", subject=lab.net,
                            decision="kept_vertical", rule="net_label_horizontal",
                            rationale=f"{lab.net} stays {was} (overlap-area "
                                      f"c0x={c0x:.2f} c180x={c180x:.2f} vs "
                                      f"c{was}x={c_keepx:.2f})")
            continue
        lab.rotation = float(0 if c0 <= c180 else 180)
        flipped += 1
        if diag is not None:
            diag.record(component="wire_hygiene", subject=lab.net,
                        decision="horizontalized", rule="net_label_horizontal",
                        rationale=f"{lab.net} {was}->{int(lab.rotation)} "
                                  f"(overlap-area c0={c0:.2f} c180={c180:.2f}; "
                                  f"guard c0x={c0x:.2f} c180x={c180x:.2f} "
                                  f"c{was}x={c_keepx:.2f})")
    return flipped


def _keep_pin_at_slide0(anchor: _XY, pin: _XY, slide: float) -> _XY:
    """SR-2125: at ``slide == 0`` return the pin itself when the snapped anchor
    writes identically to it (``%.4f``), so no one-ULP stub is drawn."""
    if slide == 0.0 and _writes_same(anchor, pin):
        return (pin[0], pin[1])
    return anchor


def _slide_labels_off_annotations(
    labels: list,                     # list[LabelGlyph] (mutated in place)
    label_owner: dict,                # id(LabelGlyph) → (ref, pad) of its pin
    occ: _Occupancy,                  # live occupancy (bodies, anns, power, titles, wires, labels)
    pin_outward,                      # (ref, pad) → outward unit vector
    geometry: Geometry,               # mutated: stub wires appended
    diag: Optional[Diagnostics] = None,
    own_body_bbox: Optional[dict] = None,  # ref → SCORER-faithful body bbox (SR-107 fix 2)
    *,
    horizontal_only: bool = False,    # SR-192 S0 lever: only 0/180 candidates
    moves_out: list | None = None,  # SR-985: per-move records for greedy salvage
    avoid_bodies: bool = False,  # SR-985 rung 2 (label_eclipse_slides): EVERY
    # candidate anchor must clear "body" obstacles, not only the anchors of
    # labels already body-grazing at their pin. The default keep-clean-labels-
    # body-exempt rule lets a CLEAN label slide INTO a foreign body (tps546c23:
    # BP6 slid into a Device:C body — a label_inside_body HARD the eclipse
    # lever's honest guard then pays for). Default False ⇒ byte-identical.
) -> tuple[int, int]:
    """Slide each net label that overlaps a HARD obstacle to a pool-clear anchor
    along its pin's outward axis, drawing a same-net stub wire so the anchor stays
    on the net's wire (ERC). Returns the count of labels moved.

    Search order — cheapest first, so a clear label stays put:
      1. current anchor, current rotation (no move);
      2. current anchor, the other three rotations (no stub needed — text just
         points a different way off the same pin);
      3. progressively longer outward slides, trying each rotation, picking the
         FIRST anchor+rotation whose label footprint clears every HARD kind AND
         whose stub doesn't cross a foreign pin/body.
    The label's own pin is exempt (the stub starts there); same-net entries are
    exempt (the label connects to them).

    Returns ``(n_moved, n_stub_wires_appended)`` so the caller can REVERT the
    whole pass (restore label snapshots + truncate the appended stubs) if a real
    re-score shows the slide raised HARD — the cascade-proof safety the protected
    targets need (the serializer re-places annotations after this, and a slid
    label can land where a moved annotation goes).

    ``own_body_bbox`` (SR-107 fix 2, opt-in — ``None`` keeps the pass byte-
    identical): ref → the SCORER-faithful body bbox of the label's OWN part.
    When the at-pin label footprint's overlap with its own body EXCEEDS the
    scorer's graze threshold (``label_inside_body`` HARD territory — the
    over-graze case ``_LABEL_HARD_KINDS``'s body exemption never meant to
    protect), the label is slid outward along ``_LABEL_SLIDE_MM`` to an anchor
    whose own-body overlap is back at/below the threshold. Sub-graze contact
    stays exempt (opamp_inverter's zero-penalty pin-graze precedent), so this
    is a THRESHOLDED trigger, not a new hard kind — the rotation-choice concern
    the body exemption comment guards against is untouched.

    ``horizontal_only`` (SR-192 S0 enrollment, lever-gated): restrict candidate
    rotations to 0/180. The R3 horizontalize pass force-flattens EVERY vertical
    net label LAST-ACTOR, so a slide that picks a rot-90/270 anchor is judging
    clearance for a rotation that will not survive — signal_chain_3block's
    SIG_AMP slid clear at rot 90, then horizontalized flat into the Cadc cap
    body (label_inside_body HARD; both horizontal footprints overlap 2.00 mm²
    there). Under the justify lever the anchor must be clear AT a horizontal
    rotation or the label stays put. Default OFF ⇒ byte-identical."""
    # SR-1293: promoted (global/hier) labels carry a hex chevron and are wider;
    # sizing them as plain let the rotate/slide search accept an anchor whose
    # real ink overlaps a neighbour. Empty ⇒ unchanged.
    _hex = getattr(geometry, "hex_label_nets", frozenset())
    from ...sch.boundary_score import DEFAULT_COSMETIC_AREA_THRESHOLD_MM2 as _GRAZE_MM2
    moved = 0
    stubs = 0
    for lab in labels:
        own = label_owner.get(id(lab))
        if own is None:
            continue                              # not a per-pin label we own
        # When the at-pin label footprint sits INSIDE a body, the scorer emits a
        # structural_pin_label cosmetic (demoted label_inside_body). Sliding the
        # anchor one+ grids outward off the pin clears the body — so we add
        # "body" to the kinds to clear for THIS label only when it currently
        # grazes a body. Clean labels (no body overlap) keep the body-exempt
        # behaviour so we don't churn them into label_over_pin_text SOFTs or
        # perturb the protected targets.
        at_pin_bb = _label_bbox(lab.net, lab.at, int(lab.rotation),
                                _glyph_justify(lab), _hex)
        grazes_body = occ.collides(at_pin_bb, net=lab.net, exempt_key=own,
                                   kinds=frozenset({"body"}))
        clear_kinds = ((_LABEL_HARD_KINDS | {"body"})
                       if (grazes_body or avoid_bodies) else _LABEL_HARD_KINDS)
        # SR-107 fix 2: thresholded OWN-body trigger. The label's faithful bbox
        # includes LABEL_CONNECTION_PAD_MM reaching BACK from the anchor — at a
        # pin tip that pad can reach over the part's own body edge, which the
        # scorer flags as an over-graze label_inside_body HARD (Qref.B IREF,
        # 2.83 mm²). Measured against the SCORER's body bbox (the caller
        # supplies it; for mirrored single-unit parts it differs from the
        # occupancy's mirror-correct bbox because the obstacle-pool parser
        # deliberately ignores (mirror …) there). Sub-graze contact is exempt.
        own_bb = own_body_bbox.get(own[0]) if own_body_bbox else None
        own_over_graze = (own_bb is not None and
                          _bbox_overlap_area(at_pin_bb, own_bb) > _GRAZE_MM2)
        # Already clear at its current placement? leave it (no churn).
        if not own_over_graze and not occ.collides(
                at_pin_bb, net=lab.net, exempt_key=own, kinds=clear_kinds):
            occ.add(at_pin_bb, net=lab.net, key=own, kind="label")
            continue
        ox, oy = pin_outward(*own)
        pin = lab.at
        chosen: Optional[tuple[_XY, int]] = None
        for slide in _LABEL_SLIDE_MM:
            # ⚠ Known blind spot (SR-985, measured 2026-08-15): snapping BOTH
            # coordinates nudges the cross-axis off an OFF-GRID pin (the ecc83
            # valve), making the stub DIAGONAL — and ``_segment_crosses_bbox``
            # conservatively rejects diagonals, so the stub clearance below
            # runs blind for those pins. Snapping only the along-axis
            # coordinate fixes that geometry but was MEASURED HARMFUL:
            # tps546c23's corpus floor regressed (0,0)→(0,1) HARD, so the
            # honest-stub variant must go through the lever process with a
            # per-design gate, not a default flip. Off-grid pins keep the old
            # (blind) behaviour for now.
            # SR-2125 (the SR-2104 pattern): slide 0 is "stay at the pin". Snapping
            # an on-grid raw pin lands one ULP off it (106.67999999999999 vs
            # 106.68), so ``anchor != pin`` below held and a stub was drawn
            # whose two ends WRITE identically — a zero-length wire in every
            # guarded frame. When the snap does not move the pin in the written
            # precision, keep the pin itself.
            anchor = _keep_pin_at_slide0(
                (_snap_grid(pin[0] + ox * slide), _snap_grid(pin[1] + oy * slide)),
                pin, slide)
            # The stub from the pin to the anchor must not cut a foreign
            # body/pin OR a placed power glyph — a wire across a glyph is the
            # wire_over_power_glyph overlay-short LETHAL (the regulator lane
            # build's pin-3 VIN stub through pin-2's GND glyph, 2026-06-12).
            # Same-net + own pin are exempt. SR-985: foreign WIRES too — a stub
            # crossing a foreign net's wire is an inter_net_wire_crossing
            # LETHAL — and the ANCHOR POINT must not land on a foreign net's
            # wire either: a label binds to whatever its anchor touches, so
            # that is an electrical bond (ecc83's Net-(P2-P1) slide minted the
            # lethal that tripped the whole-pass revert exactly this way; same
            # class as the sonde_u slid-label stub bond, SR-196).
            if slide > 0.0 and (occ.segment_collides(
                    pin, anchor, net=lab.net, exempt_key=own,
                    kinds=frozenset({"body", "pin", "power", "wire"}))
                    or occ.count(
                        (anchor[0] - 0.05, anchor[1] - 0.05,
                         anchor[0] + 0.05, anchor[1] + 0.05),
                        net=lab.net, exempt_key=own,
                        kinds=frozenset({"wire"}))):
                continue
            cand_rots = (int(lab.rotation), 0, 90, 180, 270)
            if horizontal_only:
                cand_rots = tuple(r for r in cand_rots if r % 180 == 0)
            for rot in cand_rots:
                bb = _label_bbox(lab.net, anchor, rot, _glyph_justify(lab), _hex)
                if occ.collides(bb, net=lab.net, exempt_key=own,
                                kinds=clear_kinds):
                    continue
                # Own-body-triggered slides must actually FIX the trigger:
                # the candidate's own-body overlap goes back to sub-graze.
                if own_over_graze and _bbox_overlap_area(bb, own_bb) > _GRAZE_MM2:
                    continue
                chosen = (anchor, rot)
                break
            if chosen is not None:
                break
        if chosen is None:
            # No clear slide — keep the label where it was (no regression vs the
            # at-pin default) but still register its footprint so later labels see it.
            occ.add(_label_bbox(lab.net, lab.at, int(lab.rotation),
                                _glyph_justify(lab), _hex),
                    net=lab.net, key=own, kind="label")
            continue
        anchor, rot = chosen
        stub_seg = None
        if anchor != pin:
            stub_seg = WireSeg(a=pin, b=anchor, net=lab.net)
            geometry.wires.append(stub_seg)
            stubs += 1
        if moves_out is not None:
            moves_out.append((lab, lab.at, lab.rotation, anchor, float(rot), stub_seg))
        lab.at, lab.rotation = anchor, float(rot)
        occ.add(_label_bbox(lab.net, anchor, rot, _glyph_justify(lab), _hex),
                net=lab.net, key=own, kind="label")
        moved += 1
        if diag is not None:
            diag.record(component="label_slide", subject=lab.net,
                        decision="slid", rule="label_over_annotation_slide",
                        rationale=f"{lab.net} → anchor {anchor} rot {rot} (stub from {own})")
    return moved, stubs


# SR-985: bound on the per-label salvage below — each kept/rejected move costs one
# serialize+score of the whole sheet, so a huge slide set falls back to the old
# all-or-nothing revert rather than N re-scores.
_SLIDE_GREEDY_CAP = 12
# SR-985 rung 2: under the ``label_eclipse_slides`` lever the salvage IS the
# repair mechanism — tps546c25's 31-move pass fell over this cap and shipped
# its VOUT/VPULL stack with the salvage never consulted — so the lever raises
# the bound. Lever-gated: the default path keeps the historical cap (and its
# emission) byte-identical.
_SLIDE_GREEDY_CAP_ECLIPSE = 40


def _greedy_keep_slides(moves: list, geometry: Geometry, score_fn, before,
                        *, cap: int = _SLIDE_GREEDY_CAP) -> int:
    """SR-985: salvage the improving subset after a whole-pass guard revert.

    The EXP-4 slide guard scores the WHOLE sheet once and reverts EVERY slide
    when the tuple rose — so one bad stub (ecc83: a heater-label stub that
    minted a new LETHAL) discards the other eight good slides and the sheet
    ships its at-pin label stacks. Called AFTER the caller has restored the
    pre-slide state, this re-applies the recorded moves one at a time in their
    original (deterministic) order, keeping each move only while the serialized
    lex tuple stays at-or-below the best seen so far (seeded with the pre-slide
    ``before`` — the same keep-on-equal semantics as the global guard).

    ``moves`` entries are ``(lab, old_at, old_rot, new_at, new_rot, stub|None)``
    as recorded by ``_slide_labels_off_annotations(moves_out=…)``. The stub is
    appended last and popped on rejection, so wire order is preserved for the
    kept set. Returns the number of moves kept (0 when over ``cap`` or nothing
    survives).
    """
    if len(moves) > cap:
        return 0
    best = before
    kept = 0
    for lab, old_at, old_rot, new_at, new_rot, stub in moves:
        lab.at, lab.rotation = new_at, new_rot
        if stub is not None:
            geometry.wires.append(stub)
        try:
            cand = score_fn()
        except Exception:
            cand = None
        if cand is None or cand > best:
            lab.at, lab.rotation = old_at, old_rot
            if stub is not None:
                geometry.wires.pop()
        else:
            best = cand
            kept += 1
    return kept
