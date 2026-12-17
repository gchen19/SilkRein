"""Reference / Value placement: ``_annotation_overrides`` and the ship-frame overlap repair.

Split out of :mod:`serialize` (SR-1825); re-exported there.
"""
from __future__ import annotations

from itertools import pairwise

from ..sch.bbox_touch import overlap_area
from ..sch.pair_classify import ANNOTATION_OVER_ANNOTATION_TIER
from .field_attribution import reattribute_fields
from .finish_occupancy import build_finish_occupancy
from .serialize_frame import (
    _wire_thin_bbox,
)


class _StubSeg:
    __slots__ = ("a", "b")

    def __init__(self, a, b):
        self.a, self.b = a, b


def _drawn_frames(subsys_boxes) -> list:
    """The part area of each subsystem rectangle ``emit_subsystem_box`` draws:
    the drawn frame minus its title strip (diff_pair_mirror: a rescue slot two
    rings above Crcv sat in the "receiver" strip, which the title occupancy
    box does not fully cover)."""
    from ..sch.emit import SUBSYSTEM_BOX_MARGIN as m
    return [(x0 - m, y0 - m, x1 + m, y1 + m)
            for x0, y0, x1, y1 in (subsys_boxes or {}).values()]


def _inside(box, frame) -> bool:
    return (box[0] >= frame[0] and box[1] >= frame[1]
            and box[2] <= frame[2] and box[3] <= frame[3])


def _rotation_boxes(net, anchor) -> list:
    """A power glyph's footprint at each of the four rotations."""
    from .occupancy import power_symbol_rotation_bboxes
    return power_symbol_rotation_bboxes(net, anchor)


def _power_stub_wires(power_symbols) -> list:
    """The wires a power glyph and its de-stacked PWR_FLAG are drawn on."""
    out = []
    for ps in power_symbols:
        pts = list(getattr(ps, "stub", ()) or ())
        out += [_StubSeg(a, b) for a, b in pairwise(pts) if a != b]
        fa = getattr(ps, "flag_at", None)
        if fa is not None:
            fs = list(getattr(ps, "flag_stub", ()) or ())
            if len(fs) < 2:
                fs = [ps.sym_at if ps.sym_at is not None else ps.at, fa]
            out += [_StubSeg(a, b) for a, b in pairwise(fs) if a != b]
    return out


def room_boxes(geometry, parts: dict, but=None) -> list:
    """The boxes of ``Geometry.reserved_rooms`` on this frame (SR-3000), without ``but``'s."""
    return [(parts[r].at_mm[0] + b[0], parts[r].at_mm[1] + b[1],
             parts[r].at_mm[0] + b[2], parts[r].at_mm[1] + b[3])
            for r, b in getattr(geometry, "reserved_rooms", None) or ()
            if r in parts and r != but]


class _AnnotationPass:
    """SR-1842 — the state ``_annotation_overrides`` threads through its stages.

    One instance per call: the inputs, the occupancy the placement builds and consults,
    and the ``overrides`` it returns. The function-level helpers are methods; each stage
    binds the attributes it touches to the local names its body always used. The
    function's local imports are repeated in each method that uses them (a no-op re-bind
    of an already-imported module).
    """

    def __init__(self, parts, catalog, geometry, title_bboxes, destack, escape_rings):
        self.parts, self.catalog, self.geometry = parts, catalog, geometry
        self.title_bboxes, self.destack = title_bboxes, destack
        self.escape_rings = escape_rings
        self.bodies = None
        self.occ = None
        self.wire_boxes: list = []
        self.stub_boxes: list = []
        self.power_halo: list = []
        self._hints = None
        self.placed: dict = {}
        self.frames: list = []
        self._BODY = None
        self._FAT_BASE = None
        self.overrides: dict = {}

    def lib_of(self, p):
        from silkroute.parts.authoring.pcb.footprint_registry import default_symbol_for
        return p.symbol or default_symbol_for(p.ref, p.footprint)

    def abox(self, text, anchor, just):
        from ..sch.text_layout import annotation_text_bbox
        return annotation_text_bbox(text, anchor, font_size_mm=1.27, justify=just)

    def scorer_abox(self, text, anchor, just):
        """The annotation box EXACTLY as the obstacle-pool parser models it
        (``_register_symbol_property_text`` → ``oriented_text_bbox``): a
        center-band ±(0.55·font) with a 0.15 mm pad. The placer's ``abox``
        (``annotation_text_bbox``) is baseline-anchored and extends only ~0.25 mm
        below the anchor, so it UNDER-models the scorer's ~0.85 mm downward extent
        — letting the placer read a slot as power-clear that the scorer scores as
        a HARD (opamp GND-below-Value). Use this faithful box for the de-stack
        clearance check so a stack-below slot that the scorer would flag is kept
        as a harmless self-stack instead."""
        from ..sch.label_geometry import oriented_text_bbox
        fh = 1.27
        return oriented_text_bbox(
            anchor, text_w=max(len(text), 1) * fh * 0.85,
            perp_up=fh * 1.1 / 2.0, perp_down=fh * 1.1 / 2.0,
            rotation_deg=0, justify_h=just, justify_v="center", pad=0.15)

    def struck_by_wire(self, text, anchor, just) -> bool:
        """SR-1977: would a wire run ALONG this field's reading axis through its
        drawn glyph band — the caption ruler's strike-through HARD
        (``label_over_annotation``, ``caption_ruler._wire_strikes_through_caption``)?

        The placer's wire test is an AREA test (``occ.cost(..., wire) < 0.5``),
        and a 0.1 mm wire across a 1.7 mm text band tops out near 0.17-0.44 mm²,
        so a slot whose glyphs a wire cuts in half read as a harmless graze. That
        is the ruler's own founding observation (SR-1289): area cannot see a
        strike-through, only the traversal geometry can. Measured on the
        default emit of lm2662 (C2's ``10uF`` along the GND wire) and tps546c25,
        and on bq25622_charger with ``wire_net_names`` ON: the SCL/SDA labels
        blocked R1's left side, the de-stack took the stack-below slot, and the
        SDA wire at y=154.94 ran through all of ``10K`` (wire cost 0.444 mm²).

        Same predicate, same band, same threshold as the scorer — the field's
        ``field_glyph_band`` clipped to the scorer-faithful keepout, a scorer-
        thin (0.05 mm) wire, ``_WIRE_CAPTION_TRAVERSAL_FRACTION`` — so this can
        only reject a slot the eyeball lens would call HARD. Placer fields are
        horizontal (rotation 0), which is what the ship frame draws.

        SHIP-FRAME ONLY (``escape_rings``), like SR-1025's outward rings: the
        internal score-gated emits do not price the caption ruler at all, so
        steering them by it could only drift selection; they stay byte-identical."""
        if not self.escape_rings:
            return False
        from ..sch.caption_ruler import (
            _WIRE_CAPTION_TRAVERSAL_FRACTION,
            _wire_caption_traversal,
            _wire_strikes_through_caption,
        )
        from ..sch.label_geometry import field_glyph_band
        keep = self.scorer_abox(text, anchor, just)
        band = field_glyph_band(keep, anchor, n_chars=len(text), font_mm=1.27,
                                rotation_deg=0, justify_h=just,
                                justify_v="center") or keep
        for wb in self.wire_boxes:
            if wb[2] < band[0] or wb[0] > band[2] or wb[3] < band[1] or wb[1] > band[3]:
                continue
            if (_wire_strikes_through_caption(wb, 0)
                    and _wire_caption_traversal(wb, band)
                    >= _WIRE_CAPTION_TRAVERSAL_FRACTION):
                return True
        return False

    def _nearer_foreign(self, box, ref) -> bool:
        """True when ``box`` would not read as ``ref``'s annotation: it sits
        strictly closer to some foreign part body than to its own
        (rectangle-to-rectangle gap), or farther from its own body than the
        first outward ring reaches (``PROP_CLEARANCE + PROP_SEPARATION`` plus a
        grid step of slack). Measured on opamp_difference: the ring-2 slot
        parked R3's ``10k`` 13 mm out, outside its subsystem frame."""
        from ..sch.text_layout import PROP_CLEARANCE, PROP_SEPARATION

        def gap(a, b):
            dx = max(0.0, max(a[0], b[0]) - min(a[2], b[2]))
            dy = max(0.0, max(a[1], b[1]) - min(a[3], b[3]))
            return (dx * dx + dy * dy) ** 0.5
        own = self.bodies.get(ref)
        if own is None:
            return False
        g = gap(box, own)
        if g > PROP_CLEARANCE + PROP_SEPARATION + 1.27:
            return True
        return any(gap(box, bb) < g for r, bb in self.bodies.items() if r != ref)

    def build_occupancy(self):
        """Every part body, power glyph, de-stacked flag, label, wire and title box."""
        from ..sch.geometry import body_world_bbox, unit_body_world_bboxes
        parts, catalog, geometry = self.parts, self.catalog, self.geometry
        title_bboxes, bodies, occ, _BODY = self.title_bboxes, self.bodies, self.occ, self._BODY
        _FAT_BASE, lib_of = self._FAT_BASE, self.lib_of
        bodies: dict[str, tuple] = {}
        for ref, p in parts.items():
            try:
                bodies[ref] = body_world_bbox(p, lib_of(p), catalog)
            except Exception:
                pass

        # Shared occupancy: a part's own body is exempt (key=ref) so its text may sit
        # at the body edge, while every FOREIGN body stays avoided. Power symbols use
        # the scorer-faithful bbox; placed annotations accumulate into the same set.
        # SR-717: a SEPARATED multi-unit part is several bodies in the emitted
        # file, but ``bodies[ref]`` is their union — and it is added with
        # ``key=ref``, i.e. EXEMPT for this part's own annotation. Exempting the
        # union frees U1's Reference/Value to land on top of U1's units 2..4,
        # which the scorer reads as ``annotation_over_foreign_body`` (each unit
        # is a distinct body obstacle there). Only the unit that actually CARRIES
        # the annotation is exempt — ``emit_part_symbol`` emits the fields on the
        # primary block and hides them on the extras — so the siblings go in
        # under their own keys and are avoided like any other body.
        # ``{}`` for every unseparated part ⇒ the single-box path is unchanged.
        unit_bodies: dict[str, dict] = {}
        unit_primary: dict[str, int] = {}
        for ref in bodies:
            try:
                units = unit_body_world_bboxes(parts[ref], lib_of(parts[ref]), catalog)
            except Exception:
                units = {}
            if units:
                unit_bodies[ref] = units
                unit_primary[ref] = int(getattr(parts[ref], "unit", 1) or 1)
        # SR-2230: the shared finish map. This placer counts EVERYTHING it loads
        # (``occ.count(box, exempt_key=ref)`` with no ``kinds``), so it loads the
        # kinds it always did — bodies, power glyphs + de-stacked PWR_FLAGs (a
        # real glyph the Value must not land on: the opamp_inverter HARD), labels
        # (rotation-aware, the scored box), padded wires, titles — and its PLACED
        # annotations accumulate into the same set below.
        occ = build_finish_occupancy(
            geometry, bodies=bodies, pin_tips={},
            include=frozenset({"body", "power", "wire", "label"}),
            flags=True, wire_pad=0.3,
            unit_bodies=unit_bodies, unit_primary=unit_primary)
        self.wire_boxes = [_wire_thin_bbox(w, pad=0.05) for w in geometry.wires]
        self.stub_boxes = [_wire_thin_bbox(w, pad=0.05)
                           for w in _power_stub_wires(geometry.power_symbols)]
        # SR-1710: every rotation's footprint of every power glyph. A rail glyph's
        # Value is drawn beside the arrow, where the rot-0 model has none.
        self.power_halo = [bx for ps in geometry.power_symbols
                           for bx in _rotation_boxes(
                               ps.net, ps.sym_at if ps.sym_at is not None else ps.at)]
        for tb in [*title_bboxes, *room_boxes(geometry, parts)]:
            occ.add(tb, kind="title")

        _BODY = frozenset({"body"})
        _FAT_BASE = frozenset({"body", "power", "label"})
        self.bodies, self.occ, self._BODY, self._FAT_BASE = bodies, occ, _BODY, _FAT_BASE

    def _foreign_body_area(self, sbox, the_ref):
        """Raw overlap area (mm²) of a SCORER-FAITHFUL value box against every
        FOREIGN body (the part's own body is exempt by key). This is the
        ``annotation_over_foreign_body`` kind — the worst, most unambiguous
        value_overlap, and the one a body bbox models faithfully (unlike thin
        wires or the scorer's nuanced label / same-net annotation rules, which
        the placer-side box mispredicts → an earlier broader gate false-promoted
        a Value into a NEW label_over_annotation on bus_with_third_consumer).
        Restricting the 3a extended-ring escape to the foreign-BODY case keeps the
        move provably scorer-aligned: a Value pushed off the IC body can only
        reduce annotation_over_foreign_body, never manufacture a fat/label HARD
        the scorer would catch. This is exactly the kickoff's named target
        (u3 470 / 5.23K / R29 over the BQ body)."""
        occ, _BODY = self.occ, self._BODY
        # S5.2 (SR-197): grid-pruned raw-area sum — byte-identical to the old
        # all-items scan (see Occupancy.overlap_area's byte-identity note).
        return occ.overlap_area(sbox, exempt_key=the_ref, kinds=_BODY)

    def apply_hints(self):
        """Comb annotation hints override the occupancy search for their refs."""
        parts, geometry, overrides = self.parts, self.geometry, self.overrides
        # Comb annotation hints OVERRIDE the occupancy search for the listed refs: the
        # comb planner already co-planned a rail-clear gap for each shared-tooth cap's
        # Reference/Value (the generic search above can't — only the outboard side is
        # fully clear, so it strands one caption on a rail). Stored as OFFSETS from
        # at_mm (translation-invariant); reconstruct the absolute anchor here. Defensive:
        # a malformed/absent part is skipped, never blocks emission. Empty for every
        # non-comb / shared-tooth-free build ⇒ no effect there.
        for ref, hint in (getattr(geometry, "annotation_hints", None) or {}).items():
            p = parts.get(ref)
            if p is None:
                continue
            try:
                (rdx, rdy, rj), (vdx, vdy, vj) = hint
                ax, ay = p.at_mm
                overrides[ref] = ((ax + rdx, ay + rdy, rj), (ax + vdx, ay + vdy, vj))
            except Exception:
                continue

    def _value_fallback(self, p, ref, rfin, rfbox, sides, bx0, by0, bx1, by1, cx, cy):
        """No fully-clear side: rank every candidate, then the R4/R5 de-stack ladder."""
        from ..sch.geometry import bbox_overlap
        from ..sch.text_layout import PROP_CLEARANCE, PROP_SEPARATION
        destack, escape_rings, occ = self.destack, self.escape_rings, self.occ
        _BODY, _FAT_BASE, abox = self._BODY, self._FAT_BASE, self.abox
        scorer_abox, _foreign_body_area = self.scorer_abox, self._foreign_body_area
        # No fully-clear side. Choose the candidate with the FEWEST body
        # overlaps first (annotation_over_foreign_body is worst), then
        # fewest fat-glyph overlaps (power/label), then fewest total
        # overlaps, then LOWEST area-weighted cost as a fine tiebreaker.
        # Area-cost: within the same count bucket, prefer the side whose
        # overlap area is smallest — that overlap is more likely to be
        # sub-threshold cosmetic (< 0.5 mm²) than a large-footprint HARD.
        # Keeping tot_hits before area_cost preserves the pre-existing
        # "prefer fewer overlaps regardless of area" stability.
        # Candidates: four body sides + stack-below-Reference, PLUS extended
        # outward rings (Task 3a: "don't give up at the first ring"). On a
        # crowded decap column the first-ring side is blocked by a sibling's
        # already-placed Value box (kind "ann", accumulated below), so every
        # first-ring candidate carries the same overlap and the placer stacks
        # Value on a foreign body/annotation. Pushing the text FURTHER along
        # the clear axis (2× / 3× the clearance) lets a column's stacked
        # values stagger outward as a group: each successive cap's Value
        # escapes past the prior one's box instead of piling at the same ring.
        # These extended candidates sort to HIGHER ``k`` than the first ring,
        # so they only win when STRICTLY better on (body, fat, tot, area) —
        # a first-ring spot that ties keeps its lower-k slot. Already-clean
        # parts never reach here (the fully-clear ``pick`` above returned), so
        # this is byte-neutral wherever a clear side already existed.
        stack = (rfin[0], rfin[1] + PROP_SEPARATION, rfin[2])
        cands = [(a, j) for (a, j) in sides] + [((stack[0], stack[1]), stack[2])]
        n_base = len(cands)  # first-ring + stack-below candidates (the pre-3a set)
        # Extended outward rings along each axis (Task 3a: "don't give up at the
        # first ring"). The first-ring ``sides`` sit at +PROP_CLEARANCE from the
        # body edge; step out by one and two more text-rows (PROP_SEPARATION) so a
        # blocked Value can clear a sibling's already-placed box. On a crowded
        # decap column the first ring is occupied by the prior cap's Value (kind
        # "ann"); pushing FURTHER along the clear axis lets the column's stacked
        # values stagger outward as a group. Deterministic + grid-native: offsets
        # are fixed multiples of the same grid constants the first ring uses.
        # These are appended AFTER the base set; an extended candidate is only
        # allowed to win when the base pick lands the Value on a FOREIGN BODY and
        # the longer offset strictly reduces that body-overlap area (the gate
        # below) — never to trade one overlap for another (the crystal-style
        # regression: a long offset escaping the body but grazing a neighbor's
        # value/wire; and the bus_with_third_consumer foreign-annotation false
        # promote). Foreign-body is the kind a bbox models faithfully, so the
        # move provably removes a HARD rather than manufacturing one.
        for mult in (1.0, 2.0):
            step = PROP_SEPARATION * mult
            cands += [
                ((bx1 + PROP_CLEARANCE + step, cy), "left"),    # further right
                ((cx, by1 + PROP_CLEARANCE + step), "left"),    # further below
                ((bx0 - PROP_CLEARANCE - step, cy), "right"),   # further left
                ((cx, by0 - PROP_CLEARANCE - step), "left"),    # further above
            ]
        _FAT = _FAT_BASE  # big-box HARD generators (body/power/label)
        # Score every candidate by the PRE-FIX key (body, fat, tot, area, k).
        # ``best_base`` is exactly what the pipeline picked before R4/R5 — built
        # from the BASE candidate set only, so it is byte-identical to pre-3a.
        best_base = None
        best_ext = None  # best extended-ring candidate (gated; see below)
        for k, ((ax, ay), j) in enumerate(cands):
            box = abox(p.value, (ax, ay), j)
            body_hits = occ.count(box, exempt_key=ref, kinds=_BODY)
            # Tier-aware: a power symbol / net label is a FAT box → a real
            # label_over_annotation HARD; a wire is a thin rect → usually a
            # sub-threshold cosmetic graze. So prefer a side clear of fat
            # glyphs even if it crosses a wire (HARD → cosmetic). This is what
            # lets a cap Value escape onto a power-clear side instead of
            # stacking on its own GND symbol.
            fat_hits = occ.count(box, exempt_key=ref, kinds=_FAT)
            ref_overlap = 1 if bbox_overlap(box, rfbox) else 0
            tot_hits = occ.count(box, exempt_key=ref) + ref_overlap
            # Fine tiebreaker: within same counts, minimise overlap area
            # (area-weighted). A side where the residual overlap is a tiny
            # wire graze (0.1 mm² × 0.2 = 0.02) beats one with a larger
            # overlap even at the same count — driving the overlap below the
            # scorer's 0.5 mm² cosmetic threshold.
            area_cost = occ.cost(box, exempt_key=ref)
            if k < n_base:
                base_key = (body_hits, fat_hits, tot_hits, area_cost, k)
                if best_base is None or base_key < best_base[0]:
                    # Carry the foreign-BODY overlap area (scorer-faithful box)
                    # so promotion can tell a real annotation_over_foreign_body
                    # (≥ 0.5 mm², what the floor counts) from a sub-threshold
                    # touch the golden corpus already tolerates.
                    bd = _foreign_body_area(scorer_abox(p.value, (ax, ay), j), ref)
                    best_base = (base_key, (ax, ay, j), box, bd)
            else:
                # Extended ring: rank by foreign-BODY overlap area (the scored
                # quantity, scorer-faithful box), then k for stable ties.
                ed = _foreign_body_area(scorer_abox(p.value, (ax, ay), j), ref)
                ext_key = (ed, k)
                if best_ext is None or ext_key < best_ext[0]:
                    best_ext = (ext_key, (ax, ay, j), box, ed)
        # Promote the extended candidate ONLY when it converts a REAL, scored
        # annotation_over_foreign_body (base pick's foreign-body overlap area ≥
        # the scorer's 0.5 mm² cosmetic threshold — exactly what clutter_floor
        # counts) into a body-clear spot (extended area strictly smaller). This
        # is the crowded decap-column / IC-body case the kickoff targets (u3
        # 470/5.23K/R29 over the BQ body). It is deliberately NARROW — restricted
        # to the foreign-BODY kind so the move can only REMOVE a HARD, never
        # manufacture one (an earlier broader gate that also chased foreign
        # annotations false-promoted a Value into a NEW label_over_annotation on
        # bus_with_third_consumer, invisible to the placer's box model). Every
        # passing golden stays byte-identical. Grid-native + deterministic.
        _COSMETIC = 0.5
        if (best_ext is not None and best_base[3] >= _COSMETIC
                and best_ext[3] < best_base[3] - 1e-9):
            best_base = (best_base[0], best_ext[1], best_ext[2], best_ext[3])
        # SR-1977: the base pick is a caption strike-through (a wire along the
        # glyph band — HARD in the eyeball lens, a sub-0.5 mm² graze to the area
        # tests above). Take the nearest extended-ring slot that is HARD-free on
        # every count the placer models — no foreign body / power / label /
        # title / foreign annotation, no strike-through, wire area under the
        # cosmetic threshold, off the Reference — least residual graze first.
        # None clear ⇒ keep the pick (never trade it for an unmodelled defect).
        # Fires only where the base pick IS struck, so every other sheet is
        # byte-identical; ship frame only (``struck_by_wire`` is False elsewhere).
        if self.struck_by_wire(p.value, (best_base[1][0], best_base[1][1]),
                               best_base[1][2]):
            _NOFLY_X = _FAT | frozenset({"title", "ann"})
            _esc = None
            for (ax, ay), j in cands[n_base:]:
                sb = scorer_abox(p.value, (ax, ay), j)
                if (occ.count(sb, exempt_key=ref, kinds=_NOFLY_X) > 0
                        or occ.cost(sb, exempt_key=ref,
                                    kinds=frozenset({"wire"})) >= _COSMETIC
                        or bbox_overlap(sb, rfbox)
                        or self.struck_by_wire(p.value, (ax, ay), j)):
                    continue
                # Never trade the strike-through for a MIS-ASSOCIATION: a Value
                # parked nearer a FOREIGN body than its own reads as that part's
                # (bq25622_charger: R1's 10K one ring right landed beside R2;
                # instrumentation_amp: R3's 10k stacked over R1's). A wrong value
                # on the wrong part is worse than a defaced one.
                if self._nearer_foreign(sb, ref):
                    continue
                ac = occ.cost(sb, exempt_key=ref)
                if _esc is None or ac < _esc[0]:
                    _esc = (ac, (ax, ay, j))
            if _esc is not None:
                _ax, _ay, _j = _esc[1]
                best_base = (best_base[0], _esc[1], abox(p.value, (_ax, _ay), _j),
                             _foreign_body_area(scorer_abox(p.value, (_ax, _ay), _j),
                                                ref))
        # R4/R5 (gold-validated 2026-05-31): Value must not stack on its OWN
        # Reference (kind "ann", NOT _FAT, same exempt key → it scored
        # body=0/fat=0 and the pre-fix branch landed Value on top of it:
        # "C5"+"100nF" → "C5100nF"/"C00nF"; ours had 9 such SAME-part stacks
        # vs gold's 0). When the pre-fix choice stacks on the Reference, move
        # Value to the CANONICAL stack-below-Reference slot — gold's own layout
        # (refdes above, value below), and a fixed, predictable position rather
        # than a free 4-side re-search. The free search was measured to land
        # Value on a GND power glyph the placer's occ bbox under-models vs the
        # scorer (opamp Cvn → a label_over_annotation/GND HARD) — a bad trade
        # (scorer-blind cosmetic → scorer-visible HARD). Use stack-below ONLY
        # when it is fat-clear (body/power/label) AND ref-clear; otherwise KEEP
        # the harmless self-stack (a cosmetic the scorer can't even see).
        stack_box = abox(p.value, (stack[0], stack[1]), stack[2])
        # Clearance check uses the SCORER-faithful box (see scorer_abox) so we
        # never de-stack into a power/label glyph the placer's narrower box
        # misses (opamp power_avoid_wires GND-below-Value HARD).
        stack_check = scorer_abox(p.value, (stack[0], stack[1]), stack[2])
        stack_clean = (occ.count(stack_check, exempt_key=ref, kinds=_FAT) == 0
                       and not bbox_overlap(stack_check, rfbox)
                       and not self.struck_by_wire(p.value, (stack[0], stack[1]),
                                                   stack[2]))
        # R4/R5 de-stack — FINAL EMIT ONLY (destack=False keeps best_base, so the
        # internal score-gated passes stay byte-identical; best_base above is
        # UNCHANGED). When best_base lands Value on its OWN Reference (the
        # body=0/fat=0 self-stack the "C5"+"100nF" merge comes from), escape in
        # priority order:
        #   1. AGGRESSIVE 4-side re-search (Task B) — the body side with least
        #      residual overlap that is power/label/foreign-body clear AND off the
        #      Reference, judged with the SCORER-FAITHFUL box (scorer_abox /
        #      oriented_text_bbox, ~0.85 mm downward extent). The placer's narrow
        #      abox under-models that extent, so the *previous* free search landed
        #      opamp Cvn's Value on a GND glyph the scorer flags HARD; the faithful
        #      box rejects exactly those sides, so the search is now HARD-safe.
        #   2. else the canonical stack-below-Reference slot, if scorer-clean.
        #   3. (SR-1025) else the same re-search over the EXTENDED outward rings
        #      (``cands[n_base:]`` — +1 / +2 text-rows past the first ring, the
        #      Task 3a set). On bq25622's C3 every first-ring side is a no-fly
        #      glyph except "above", which IS the Reference's slot, and the
        #      stack-below slot sits on the GND glyph — so the ladder fell through
        #      to "keep" while ring-2-right was fully clear (0 hits, 0 area).
        #      ``best_base`` only ever promotes an extended candidate for a
        #      ≥0.5 mm² foreign-BODY overlap, so a self-stack could never reach
        #      the rings that would have cleared it. Same faithful-box criteria,
        #      nearest ring first on a cost tie, so it is exactly as HARD-safe as
        #      step 1 and deterministic.
        #   4. else keep the harmless self-stack (a cosmetic the scorer demotes).
        # Gate on the SCORER-faithful Value×Reference overlap AREA (not the narrow-
        # abox boolean): the placer's abox is narrower than the scorer's
        # oriented_text_bbox, so a boolean abox-overlap fired even when the scorer
        # sees a sub-threshold (<0.5 mm²) touch it does NOT flag — moving a Value
        # the scorer is fine with and (on opamp) landing it on cosmetic wire grazes
        # (power_avoid_wires lex-neutrality regression). Match the scorer's
        # cosmetic-area threshold so we only de-stack a REAL same-part overlap.
        _vb_sc = scorer_abox(p.value, (best_base[1][0], best_base[1][1]), best_base[1][2])
        _rb_sc = scorer_abox(p.ref, (rfin[0], rfin[1]), rfin[2])
        _self_ov = (max(0.0, min(_vb_sc[2], _rb_sc[2]) - max(_vb_sc[0], _rb_sc[0]))
                    * max(0.0, min(_vb_sc[3], _rb_sc[3]) - max(_vb_sc[1], _rb_sc[1])))
        if destack and _self_ov > 0.5:
            # Re-search the four sides for the least-overlap spot that is at least
            # HARD-free (no foreign body / power / label, no over-threshold wire)
            # and cross-free (no subsystem-box title / foreign refdes-value), off
            # the Reference — judged with the scorer-faithful box. The move is
            # DEFAULT-LEX-CLEAN on every deterministic fixture (A/B-verified vs the
            # conservative de-stack: identical lex tuples) — it removes the
            # opt-in-visible annotation merge for at most a SUB-THRESHOLD wire graze
            # (COSMETIC, below the render threshold) — a tier-appropriate legibility
            # win. The lone cosmetic shift is opamp under power_avoid_wires=True
            # (its rerouted layout has no clean escape side); that's asserted at the
            # serious-tier in test_power_avoid_wires_…_lex_neutral.
            _NOFLY = _FAT | frozenset({"title", "ann"})
            _WIRE = frozenset({"wire"})

            def _clear_escape(ring, *, p=p, ref=ref, rfbox=rfbox,
                              _NOFLY=_NOFLY, _WIRE=_WIRE, strict=False):
                """Least-graze candidate of ``ring`` that is HARD-free (no foreign
                body / power / label / title / foreign annotation, no over-threshold
                wire) and off the Reference, judged with the scorer-faithful box.
                Strict ``<`` keeps the FIRST of equal-cost candidates, i.e. the
                nearest ring / the canonical side order. ``None`` when every
                candidate is blocked. The per-part loop variables are bound as
                keyword defaults (B023): both calls happen in this iteration, so
                the binding is a no-op behaviourally.

                ``strict`` (SR-1977) additionally refuses a caption strike-through
                and a slot nearer a foreign body than the part's own (a
                mis-association). It is only asked for by :func:`_escape` when the
                historical pick IS struck, so every other sheet is untouched."""
                best = None
                for (ax, ay), j in ring:
                    sb = scorer_abox(p.value, (ax, ay), j)
                    if occ.count(sb, exempt_key=ref, kinds=_NOFLY) > 0:
                        continue
                    if occ.cost(sb, exempt_key=ref, kinds=_WIRE) >= 0.5:
                        continue
                    if bbox_overlap(sb, rfbox):
                        continue
                    if strict and (self.struck_by_wire(p.value, (ax, ay), j)
                                   or self._nearer_foreign(sb, ref)):  # SR-1977
                        continue
                    ac = occ.cost(sb, exempt_key=ref)  # all-kinds: prefers least graze
                    if best is None or ac < best[0]:
                        best = (ac, (ax, ay, j), abox(p.value, (ax, ay), j))
                return best

            def _escape(ring, *, p=p):
                """SR-1977: the historical escape, unless its pick is a caption
                strike-through — then the strict re-search of the SAME ring. If
                that finds nothing the historical pick stands: falling through
                to the lower rungs instead was measured to trade the defaced
                text for a value parked beside the wrong part (instrumentation_
                amp R3, opamp_difference R3), which reads worse."""
                got = _clear_escape(ring)
                if got is not None and self.struck_by_wire(p.value, got[1][:2],
                                                           got[1][2]):
                    got = _clear_escape(ring, strict=True) or got
                return got

            aggressive = _escape(sides)
            if aggressive is not None:
                vfin, vfbox = aggressive[1], aggressive[2]
            elif stack_clean:
                vfin, vfbox = (stack[0], stack[1], stack[2]), stack_box
            else:
                # SR-1025: the outward rings (step 3) — never a first-ring or
                # stack-below trade, only the rung between them and "keep".
                # SHIP-FRAME ONLY (``escape_rings``): the three internal
                # score-gated emits that run the ladder with the de-stack ON
                # must stay byte-identical (see ``destack_escape_rings``).
                outward = _escape(cands[n_base:]) if escape_rings else None
                if outward is not None:
                    vfin, vfbox = outward[1], outward[2]
                else:
                    vfin, vfbox = best_base[1], best_base[2]
        else:
            vfin, vfbox = best_base[1], best_base[2]
        return vfin, vfbox

    def stub_grazed(self, text, anchor, just) -> bool:
        """SR-1710: does this field's scorer-faithful box touch a drawn power stub?"""
        from ..sch.geometry import bbox_overlap
        sb = self.scorer_abox(text, anchor, just)
        return any(bbox_overlap(sb, b) for b in self.stub_boxes)

    def _record(self, ref, rfin, rfbox, vfin, vfbox, bb):
        """Occupy the placed Reference + Value and remember them (SR-1710)."""
        self.occ.add(rfbox, kind="ann")
        self.occ.add(vfbox, kind="ann")
        self.placed[ref] = (rfin, rfbox, vfin, vfbox, bb)

    def clear_power_stubs(self):
        """SR-1710: move a Value off a power-glyph stub the occupancy never held.

        The occupancy holds ``geometry.wires`` only. A power glyph's stub
        (``ps.stub``) and a de-stacked PWR_FLAG's leg (``ps.flag_stub``) are
        drawn as wires too, but are not in that list, so a slot they cross reads
        as clear. On push_pull_output the SR-1651 DRIVE flag took the slot left of
        Q1, and ``pick`` then took the slot above Q1, where the collector's +5V
        stub runs through "2N3904" (a 0.16 mm² graze).

        Runs after every part is placed, so it sees every annotation. A Value
        that touches a stub moves to the first slot of the base and extended
        rings that touches no body (its own included), power glyph (in any of
        its four rotations, which covers a rail's Value drawn beside the arrow —
        diff_pair_mirror's VCC), label, title, annotation, wire, stub or
        comb-hinted field; has no wire between it and the body; stays inside the
        part's subsystem frame; is off the Reference; and is not nearer a
        foreign body than the part's own (SR-1977's mis-association rule). None
        qualifies => the pick stands, so this can only remove a graze.

        SHIP-FRAME ONLY (``escape_rings``), like SR-1977's strike-through test:
        the score frames inside ``_run_once`` (refine guards, the flag gate,
        ``_ship_frame_lex_cost``) keep their placement, so no selection moves.
        Measured without that gate, the moved Values steered those frames to
        other geometry (bus_with_third_consumer took a collinear inter-net wire
        LETHAL)."""
        if not self.escape_rings or not self.stub_boxes:
            return
        for ref in sorted(self.placed):
            p = self.parts[ref]
            rfin, rfbox, vfin, vfbox, bb = self.placed[ref]
            if not self.stub_grazed(p.value, (vfin[0], vfin[1]), vfin[2]):
                continue
            got = self._stub_free_slot(p, ref, rfin, rfbox, vfbox, bb)
            if got is None:
                continue
            self.overrides[ref] = (rfin, got)
            self.occ.add(self.abox(p.value, (got[0], got[1]), got[2]), kind="ann")

    def _stub_free_slot(self, p, ref, rfin, rfbox, vfbox, bb):
        """The first qualifying slot for :meth:`clear_power_stubs`, or None."""
        from ..sch.geometry import bbox_overlap
        from ..sch.text_layout import PROP_CLEARANCE, PROP_SEPARATION
        occ = self.occ
        bx0, by0, bx1, by1 = bb
        cx, cy = (bx0 + bx1) / 2.0, (by0 + by1) / 2.0
        cands = [((rfin[0], rfin[1] + PROP_SEPARATION), rfin[2])]
        for step in (0.0, PROP_SEPARATION, 2.0 * PROP_SEPARATION):
            cands += [
                ((bx1 + PROP_CLEARANCE + step, cy), "left"),
                ((cx, by1 + PROP_CLEARANCE + step), "left"),
                ((bx0 - PROP_CLEARANCE - step, cy), "right"),
                ((cx, by0 - PROP_CLEARANCE - step), "left"),
            ]
        nofly = self._FAT_BASE | frozenset({"title", "ann", "wire"})
        hinted = self._hint_boxes()
        frame = next((f for f in self.frames if _inside(bb, f)), None)
        for (ax, ay), j in cands:
            sb = self.scorer_abox(p.value, (ax, ay), j)
            # The part's own placed Value is an "ann" entry: don't count it.
            hits = occ.count(sb, exempt_key=ref, kinds=nofly) - (
                1 if bbox_overlap(sb, vfbox) else 0)
            if (hits > 0
                    or bbox_overlap(sb, rfbox) or bbox_overlap(sb, bb)
                    or (frame is not None and not _inside(sb, frame))
                    or self.stub_grazed(p.value, (ax, ay), j)
                    or any(bbox_overlap(sb, h) for h in self.power_halo)
                    or any(r != ref and bbox_overlap(sb, h) for r, h in hinted)
                    or self._wire_between(sb, bb)
                    or self._nearer_foreign(sb, ref)):
                continue
            return (ax, ay, j)
        return None

    def _hint_boxes(self) -> list:
        """``(ref, box)`` of every comb-hinted field. ``apply_hints`` writes them
        AFTER every part is placed, so the occupancy never holds them
        (mcu_decoupling_congestion: a rescued ``1u`` landed on a hinted ``100n``)."""
        if self._hints is None:
            self._hints = []
            for ref, hint in (getattr(self.geometry, "annotation_hints", None) or {}).items():
                p = self.parts.get(ref)
                if p is None:
                    continue
                try:
                    (rdx, rdy, rj), (vdx, vdy, vj) = hint
                    ax, ay = p.at_mm
                except Exception:
                    continue
                self._hints += [
                    (ref, self.scorer_abox(p.ref, (ax + rdx, ay + rdy), rj)),
                    (ref, self.scorer_abox(p.value, (ax + vdx, ay + vdy), vj))]
        return self._hints

    def _wire_between(self, box, body) -> bool:
        """Does a wire or stub cross the gap between ``box`` and its part's body?
        A Value read across a wire reads as the next part's (hysteresis_comparator
        R2, signal_chain_3block Cbulk: the rescue's left slot sat past a wire)."""
        from ..sch.geometry import bbox_overlap
        lo_y, hi_y = max(box[1], body[1]), min(box[3], body[3])
        lo_x, hi_x = max(box[0], body[0]), min(box[2], body[2])
        if box[0] >= body[2] and lo_y < hi_y:
            gap = (body[2], lo_y, box[0], hi_y)
        elif box[2] <= body[0] and lo_y < hi_y:
            gap = (box[2], lo_y, body[0], hi_y)
        elif box[1] >= body[3] and lo_x < hi_x:
            gap = (lo_x, body[3], hi_x, box[1])
        elif box[3] <= body[1] and lo_x < hi_x:
            gap = (lo_x, box[3], hi_x, body[1])
        else:
            return False
        return any(bbox_overlap(gap, w) for w in self.wire_boxes + self.stub_boxes)

    def place(self, ref):
        """Reference/Value for one part: keep a clear default, else pick clear sides."""
        from ..sch.geometry import bbox_overlap
        from ..sch.text_layout import PROP_CLEARANCE, PROP_SEPARATION, property_offsets
        parts, catalog, bodies, occ = self.parts, self.catalog, self.bodies, self.occ
        _FAT_BASE, overrides, lib_of = self._FAT_BASE, self.overrides, self.lib_of
        abox, scorer_abox = self.abox, self.scorer_abox
        _foreign_body_area = self._foreign_body_area
        p = parts[ref]
        bb = bodies.get(ref)
        if bb is None:
            return
        bx0, by0, bx1, by1 = bb
        cx, cy = (bx0 + bx1) / 2.0, (by0 + by1) / 2.0

        (roff, rj), (voff, vj) = property_offsets(p.rotation_deg, catalog.body_bbox(lib_of(p)))
        rdef = (p.at_mm[0] + roff[0], p.at_mm[1] + roff[1])
        vdef = (p.at_mm[0] + voff[0], p.at_mm[1] + voff[1])
        rbox, vbox = abox(p.ref, rdef, rj), abox(p.value, vdef, vj)
        # Body-side candidate anchors (Reference then Value on distinct clear
        # sides). Defined before the early-out so the faithful Reference escape
        # can reach them too.
        sides = [
            ((bx1 + PROP_CLEARANCE, cy), "left"),    # right
            ((cx, by1 + PROP_CLEARANCE), "left"),    # below
            ((bx0 - PROP_CLEARANCE, cy), "right"),   # left
            ((cx, by0 - PROP_CLEARANCE), "left"),    # above
        ]

        _NOFLY_R = _FAT_BASE | frozenset({"title"})

        def ref_faithful_escape(rfin, rfbox):
            """Faithful-box Reference escape. ``pick`` / the narrow early-out judge the
            Reference with ``abox`` (baseline-anchored, ~0.25 mm below the anchor); the
            scorer uses the wider ``scorer_abox`` (~0.85 mm extent), so a Reference that
            reads clear here can still land a ≥0.5 mm² FOREIGN-BODY HARD — the max38641
            ``U1`` / tps546c25 ``C1`` refdes over a neighbour cap. When it does, move it
            to the FIRST base or extended-ring spot clear of every HARD-generating glyph
            (foreign body / power / label / title); a wire graze is tolerated (cosmetic —
            the same tier trade the Value escape below makes).

            The dirty test is FOREIGN-BODY ONLY, deliberately: a body bbox is the one
            HARD kind the placer models faithfully, so a Reference pushed off it can only
            reduce annotation_over_foreign_body. The label / power / title boxes the
            placer holds DIVERGE from the scorer's (same-net / hidden-GND-text / nuanced
            pair rules) — gating the FIRE on them false-fires on clean goldens
            (bus_with_third_consumer R1, diff_pair_mirror 49R9: the placer box reads a
            ≥0.5 mm² label/power overlap the scorer does not flag). Those label / power
            over-annotation cases need a re-score gate, not a placer-box gate — deferred.
            The no-fly guard on the DESTINATION (which does include power/label/title) is
            safe: it only rejects a candidate, never manufactures a move. Returns the
            input UNCHANGED when the Reference is already body-clean (< 0.5 mm²) or no
            clear spot exists → byte-identical: a passing golden has 0
            annotation_over_foreign_body (floor), so it never moves. Deterministic."""
            if _foreign_body_area(
                    scorer_abox(p.ref, (rfin[0], rfin[1]), rfin[2]), ref) < 0.5:
                return rfin, rfbox
            r_cands = list(sides)
            for mult in (1.0, 2.0):
                step = PROP_SEPARATION * mult
                r_cands += [
                    ((bx1 + PROP_CLEARANCE + step, cy), "left"),    # further right
                    ((cx, by1 + PROP_CLEARANCE + step), "left"),    # further below
                    ((bx0 - PROP_CLEARANCE - step, cy), "right"),   # further left
                    ((cx, by0 - PROP_CLEARANCE - step), "left"),    # further above
                ]
            for (ax, ay), jj in r_cands:
                if occ.count(scorer_abox(p.ref, (ax, ay), jj),
                             exempt_key=ref, kinds=_NOFLY_R) == 0:
                    return (ax, ay, jj), abox(p.ref, (ax, ay), jj)
            return rfin, rfbox

        if not occ.collides(rbox, exempt_key=ref) and \
           not occ.collides(vbox, exempt_key=ref) and \
           not bbox_overlap(rbox, vbox):
            # Narrow-box clear. The Reference may still be faithful-dirty over a
            # FOREIGN BODY (U1 over a cap the narrow box under-models); nudge ONLY it —
            # the Value keeps its clear default. Where the Reference is already
            # body-clean (the common case, and every passing golden) byte-identical.
            rfin, rfbox = ref_faithful_escape((rdef[0], rdef[1], rj), rbox)
            if (rfin[0], rfin[1], rfin[2]) != (rdef[0], rdef[1], rj):
                overrides[ref] = (rfin, (vdef[0], vdef[1], vj))
            # (an unmoved Reference comes back as (rdef, rbox) itself)
            self._record(ref, rfin, rfbox, (vdef[0], vdef[1], vj), vbox, bb)
            return  # default already clear → leave it (no churn)

        def pick(text, taken):
            for (ax, ay), j in sides:
                box = abox(text, (ax, ay), j)
                if occ.collides(box, exempt_key=ref):
                    continue
                if any(bbox_overlap(box, t) for t in taken):
                    continue
                return (ax, ay, j), box
            return None

        rsel = pick(p.ref, [])
        rfin, rfbox = (rsel[0], rsel[1]) if rsel is not None \
            else ((rdef[0], rdef[1], rj), rbox)
        # Faithful-box escape covers the case ``pick`` cleared a narrow spot the
        # scorer still flags as a foreign-body HARD (see ref_faithful_escape).
        rfin, rfbox = ref_faithful_escape(rfin, rfbox)
        vsel = pick(p.value, [rfbox])
        if vsel is not None:
            vfin, vfbox = vsel[0], vsel[1]
        else:
            vfin, vfbox = self._value_fallback(
                p, ref, rfin, rfbox, sides, bx0, by0, bx1, by1, cx, cy)
        overrides[ref] = (rfin, vfin)
        self._record(ref, rfin, rfbox, vfin, vfbox, bb)


def _annotation_overrides(parts: dict, catalog, geometry, title_bboxes: list,
                          *, destack: bool = True,
                          escape_rings: bool = False,
                          subsys_boxes: dict | None = None) -> dict:
    """Occupancy-aware Reference/Value placement.

    ``emit_part_symbol``'s default (``property_offsets``) places annotations from
    the body bbox + rotation alone — blind to the power symbols, net labels, and
    wires that land at the part's pins. That produces ``label_over_annotation`` /
    ``annotation_over_foreign_body`` HARDs (a cap's Value below it collides with
    its GND symbol; a net label lands on a neighbor's Reference).

    For each part we check whether the DEFAULT anchors collide with any glyph
    obstacle; only if so do we search the four body sides for a clear spot
    (Reference and Value on distinct clear sides). Parts whose default is already
    clear keep it (no override) — so fixtures that already pass don't shift.
    Returns ``{ref: ((rx, ry, rjust), (vx, vy, vjust))}`` for overridden parts.

    Phase 3 (unified occupancy): the obstacle set is now a shared
    :class:`Occupancy`, and — critically — power symbols are modelled with the
    SCORER-faithful :func:`power_symbol_bbox` rather than the legacy
    ``_pwr_glyph_bbox``. The two disagreed: the placer put the Value text along
    the pin ``outward`` axis, but the scorer hides GND text and renders rail text
    LATERALLY. That divergence was the dominant ``label_over_annotation`` HARD
    generator — the placer dodged a phantom box and "cleared" a spot that the
    scored file flagged. With one faithful model, clear-here == clear-in-the-file.
    """
    a = _AnnotationPass(parts, catalog, geometry, title_bboxes, destack, escape_rings)
    a.build_occupancy()
    a.frames = _drawn_frames(subsys_boxes)
    for ref in sorted(parts):
        a.place(ref)
    a.clear_power_stubs()
    reattribute_fields(a)  # SR-2353: a field that reads as a neighbour's (ship frame)
    a.apply_hints()
    return a.overrides


def _repair_ship_annotation_overlaps(parts, catalog, geometry, ann_overrides,
                                     *, driven_power_nets=frozenset(),
                                     subsys_boxes=None,
                                     title_bboxes=()) -> int:
    """SR-656: bounded SHIP-frame repair of ``label_over_annotation`` HARDs the
    final-emit-only ``horizontal_fields`` setting creates AFTER every scoring
    gate has run.

    The selector/score frame emits Reference/Value fields at angle 0, so a
    90°/270° part's text scores VERTICAL; the ship frame counter-rotates the
    field and the text renders HORIZONTAL — wider, and nothing re-checks the
    artifact. Three corpus fixtures shipped a real ``label_over_annotation``
    HARD this way (i2c_bidir_ports '+3V3' over R2's Reference, four_sided_chip
    'VCC' over a 100nF Value, bus_with_third_consumer 'D0' over a '100' Value)
    while their selector lex read HARD-clean.

    Discipline copied from :func:`_relocate_pierced_glyphs` (the existing
    ship-frame actor):

    * **Trigger on the ACTUAL scored defect** — the pool oracle
      (``build_pool_from_geometry``) taught the ship-frame field angle
      (``horizontal_fields=True``) + the exact ``ann_overrides`` this serialize
      call will emit. Only a HARD ``label_over_annotation`` whose FREE_TEXT
      obstacle is a part's own Reference/Value property fires the pass, so a
      defect-free sheet stays byte-identical.
    * **Move TEXT only** — a repaired field gets a new ``ann_overrides`` anchor;
      wires, symbol bodies, power glyphs, and labels are never touched, so the
      move is wire-safe by construction.
    * **Score-gated accept** — each candidate is re-scored on the same ship-frame
      oracle and kept only when HARD strictly drops with LETHAL and SOFT not
      rising (post-repair lex <= pre-repair lex); otherwise it reverts, so the
      repair can never buy a new defect it can see.

    Candidates walk the four body sides plus two extended rings (the
    ``ref_faithful_escape`` fan) in both justifies, pre-filtered with the
    parser-faithful ship-frame text box against power/label/title/foreign-body/
    annotation obstacles (zero tolerance) and wires (< the scorer's 0.5 mm²
    cosmetic threshold). Leaves a field put when nothing clears (never
    regresses). Mutates ``ann_overrides`` in place; returns the count repaired.
    """
    from silkroute.parts.authoring.pcb.footprint_registry import default_symbol_for

    from ..sch.boundary_score import score_pool
    from ..sch.geometry import body_world_bbox
    from ..sch.obstacle_pool_from_geometry import build_pool_from_geometry
    from ..sch.text_layout import property_offsets

    subsys_boxes = subsys_boxes or {}

    def lib_of(p):
        return p.symbol or default_symbol_for(p.ref, p.footprint)

    def final_fields(ref):
        """``((rx, ry, rj), (vx, vy, vj))`` exactly as ``emit_part_symbol``
        will place this part's fields under the current ``ann_overrides``."""
        ov = ann_overrides.get(ref)
        if ov is not None:
            return ov
        p = parts[ref]
        (roff, rj), (voff, vj) = property_offsets(
            p.rotation_deg, catalog.body_bbox(lib_of(p)))
        return ((p.at_mm[0] + roff[0], p.at_mm[1] + roff[1], rj),
                (p.at_mm[0] + voff[0], p.at_mm[1] + voff[1], vj))

    def score_frame(ov):
        pool = build_pool_from_geometry(
            geometry, parts, catalog, driven_power_nets=driven_power_nets,
            subsys_boxes_override=subsys_boxes,
            horizontal_fields=True, ann_overrides_override=ov)
        return score_pool(pool, detect_net_merge=True,
                          detect_wire_over_pin_stub=True,
                          detect_wire_body_lethal=True,
                          detect_overlay_short=True,
                          detect_annotation_stack=True)

    sc0 = score_frame(ann_overrides)
    cur_lex = sc0.lex_tuple()
    targets = _annotation_repair_targets(sc0, len(subsys_boxes), sorted(parts))
    if not targets:
        return 0

    repaired = 0
    # Bounded by design: at most 6 HARD targets (as before) and 6 self-stacks.
    hard_t = [t for t in targets if t[2] == "hard"][:6]
    soft_t = [t for t in targets if t[2] == "soft"][:6]
    for ref, field_idx, mode in hard_t + soft_t:
        p = parts.get(ref)
        if p is None:
            continue
        try:
            bb = body_world_bbox(p, lib_of(p), catalog)
        except Exception:
            continue
        occ = _annotation_repair_occ(parts, catalog, geometry, title_bboxes,
                                     ref, final_fields, lib_of)
        lex1 = _try_repair_field(p, ref, field_idx, bb, occ, ann_overrides,
                                 final_fields, score_frame, cur_lex, mode=mode)
        if lex1 is not None:
            cur_lex = lex1
            repaired += 1
    return repaired


def _try_repair_field(p, ref, field_idx, bb, occ, ann_overrides,
                      final_fields, score_frame, cur_lex, mode="hard"):
    """One field's bounded candidate walk. Applies the first candidate the
    accept gate keeps (mutating ``ann_overrides``) and returns its lex; returns
    None (with ``ann_overrides`` untouched) when nothing clears.

    ``mode`` (SR-1464): ``"hard"`` is the SR-656 contract — a HARD
    ``label_over_annotation`` target, accepted when HARD strictly drops with
    LETHAL/SOFT not rising. ``"soft"`` is a self-stack target (the part's own
    Reference over its own Value): the INLINE slots — the Value on the
    Reference's row, after it ("C1 4.7uF") or before it — are walked FIRST,
    then the side fan; accepted when SOFT strictly drops with LETHAL/HARD not
    rising. Both are judged by the same full ship-frame re-score, so a slot
    that would displace a neighbour into a new overlap is refused by the
    score itself rather than by a box model that cannot see it."""
    _COSMETIC = 0.5
    _SCORE_CAP = 24        # scored candidates per field — bounded by design
    _NOFLY = frozenset({"body", "power", "label", "title", "ann"})
    rfin, vfin = final_fields(ref)
    text = p.ref if field_idx == 0 else p.value
    sib = vfin if field_idx == 0 else rfin
    sib_text = p.value if field_idx == 0 else p.ref
    sib_box = _ship_prop_box(sib_text, (sib[0], sib[1]), sib[2], p.rotation_deg)

    cands = _annotation_side_candidates(bb)
    if mode == "soft" and field_idx == 1 and int(p.rotation_deg) % 180 == 0:
        # Inline slots, from the Reference's SHIP-frame box (unrotated parts
        # only: a 90°/270° field is counter-rotated by horizontal_fields and
        # "the same row" means something else there — the side fan covers it).
        cands = _inline_caption_candidates(sib_box, rfin[1]) + cands

    def accept(lex1):
        if mode == "soft":
            # #129: the self-stack's own tier strictly drops and no other
            # tier rises — SOFT when SR-1464 landed, HARD since #129.
            i = int(ANNOTATION_OVER_ANNOTATION_TIER)
            return (all(lex1[k] <= cur_lex[k] for k in range(3))
                    and lex1[i] < cur_lex[i])
        return (lex1[0] <= cur_lex[0] and lex1[1] < cur_lex[1]
                and lex1[2] <= cur_lex[2])

    scored = 0
    for (ax, ay), j in cands:
        if scored >= _SCORE_CAP:
            break
        cb = _ship_prop_box(text, (ax, ay), j, p.rotation_deg)
        if occ.count(cb, exempt_key=ref, kinds=_NOFLY) > 0:
            continue
        # OWN body too: the scorer exempts a part's own annotation-over-body
        # (symbol-library defaults sit at the body edge), so the score gate is
        # blind to it — but a side anchor whose combined-angle text grows the
        # MIRRORED way renders the value straight THROUGH its own glyph
        # (render-verified: C2's '100nF' across its own cap plates). Judge it
        # here, geometrically, since no score can.
        if _rect_overlap_area(cb, bb) >= 0.25:
            continue
        if occ.overlap_area(cb, exempt_key=ref,
                            kinds=frozenset({"wire"})) >= _COSMETIC:
            continue
        if _rect_overlap_area(cb, sib_box) >= _COSMETIC:
            continue
        trial = ((ax, ay, j), vfin) if field_idx == 0 else (rfin, (ax, ay, j))
        prev = ann_overrides.get(ref)
        ann_overrides[ref] = trial
        lex1 = score_frame(ann_overrides).lex_tuple()
        scored += 1
        # Accept (see ``accept``): the target tier strictly drops and no tier
        # above it rises ⇒ post-repair lex < pre-repair lex. Revert otherwise
        # (per-candidate).
        if accept(lex1):
            return lex1
        if prev is None:
            del ann_overrides[ref]
        else:
            ann_overrides[ref] = prev
    return None


_rect_overlap_area = overlap_area  # SR-2400: the shared, touch-tolerant overlap


def _ship_prop_box(text, anchor, just, part_rot):
    """The annotation bbox EXACTLY as the pool parser registers it from the
    ship-frame file (``_register_symbol_property_text``): emit's ``prop_angle``
    combined with the symbol rotation, 0.85·font char width, ±0.55·font center
    band, 0.15 mm pad.

    SR-1742: ``just`` is WORLD intent, and ``emit_part_symbol`` now writes the
    token KiCad draws as that intent (a combined 180/270 or a reading-axis
    mirror swaps it), so the parsed box is the UPRIGHT box under ``just`` —
    the half-turn is folded out here rather than modelled as a flip."""
    from ..sch.label_geometry import oriented_text_bbox

    prop_rot = 90 if int(part_rot) % 180 == 90 else 0
    eff_rot = (prop_rot + int(part_rot)) % 180
    fh = 1.27
    return oriented_text_bbox(
        (round(anchor[0], 4), round(anchor[1], 4)),
        text_w=max(len(text), 1) * fh * 0.85,
        perp_up=fh * 1.1 / 2.0, perp_down=fh * 1.1 / 2.0,
        rotation_deg=eff_rot, justify_h=(just or "left"),
        justify_v="center", pad=0.15)


def _annotation_repair_targets(sc0, n_boxes: int, order: list) -> list:
    """(ref, field_idx 0=Reference 1=Value) for every HARD
    ``label_over_annotation`` in ``sc0`` whose annotation is a part property.

    ``build_pool_from_geometry`` seeds part-symbol uuids as ``sym/<idx>`` with
    idx running boxes-then-sorted-parts (the serialize emission order its oracle
    contract mirrors), so the prop obstacle uuid ``sym/<idx>/prop/<field>``
    resolves to (ref, field) directly."""
    def resolve(item):
        if "/prop/" not in item:
            return None
        sym_part, field_name = item.rsplit("/prop/", 1)
        if field_name not in ("reference", "value") or \
                not sym_part.startswith("sym/"):
            return None
        try:
            idx = int(sym_part.split("/", 1)[1]) - n_boxes
        except ValueError:
            return None
        if not (0 <= idx < len(order)):
            return None
        return order[idx], (0 if field_name == "reference" else 1)

    targets: list[tuple[str, int, str]] = []
    for v in sc0.hard:
        if v.kind.value != "label_over_annotation":
            continue
        for item in v.items:
            r = resolve(item)
            if r is not None and (*r, "hard") not in targets:
                targets.append((*r, "hard"))
    # SR-1464: a part's OWN Reference over its OWN Value — the placer's
    # last-resort self-stack (its four-side re-search and stack-below slot both
    # blocked). Under detect_annotation_stack only, invisible to the production
    # lens, and until SR-1464 to this pass: it only ever looked at the HARD
    # label_over_annotation. Target the VALUE and let the walk try the INLINE
    # slots first (see _try_repair_field). Read at the kind's own tier (SOFT
    # then, HARD since #129) so a re-tier cannot silently turn the pass off.
    hard_refs = {t[0] for t in targets}
    soft: list[tuple[str, int, str]] = []
    for v in getattr(sc0, ANNOTATION_OVER_ANNOTATION_TIER.name.lower()):
        if v.kind.value != "annotation_over_annotation" or len(v.items) != 2:
            continue
        a, b = resolve(v.items[0]), resolve(v.items[1])
        if a is None or b is None or a[0] != b[0] or {a[1], b[1]} != {0, 1}:
            continue
        if a[0] in hard_refs:
            continue   # the HARD walk on this part runs first; one field at a time
        tgt = (a[0], 1, "soft")
        if tgt not in soft:
            soft.append(tgt)
    return sorted(targets) + sorted(soft)


def _annotation_repair_occ(parts, catalog, geometry, title_bboxes, ref,
                           final_fields, lib_of):
    """Ship-frame occupancy for the repair pre-filter (the accept stays with
    the pool score). ``ref``'s own body/fields are exempt by key; everything
    else is the obstacle set label_over_annotation /
    annotation_over_foreign_body / the annotation stack score against.

    SR-2230: one call to the shared finish builder — every body keyed by ref, the
    OTHER parts' SHIP-frame Reference/Value boxes as ``ann`` (keyed), glyphs +
    de-stacked flags, labels, padded wires and titles."""
    from ..sch.geometry import body_world_bbox

    bodies: dict = {}
    ann: list = []
    for r2, p2 in parts.items():
        try:
            bodies[r2] = body_world_bbox(p2, lib_of(p2), catalog)
        except Exception:
            continue
        if r2 == ref:
            continue
        try:
            (r2r, r2v) = final_fields(r2)
            ann.append((r2, _ship_prop_box(p2.ref, (r2r[0], r2r[1]), r2r[2],
                                           p2.rotation_deg)))
            ann.append((r2, _ship_prop_box(p2.value, (r2v[0], r2v[1]), r2v[2],
                                           p2.rotation_deg)))
        except Exception:
            continue
    return build_finish_occupancy(
        geometry, bodies=bodies, pin_tips={},
        titles=[*title_bboxes, *room_boxes(geometry, parts, but=ref)],
        include=frozenset({"body", "ann", "title", "power", "wire", "label"}),
        flags=True, wire_pad=0.3, ann=ann)


# SR-1464: gap between a Reference and an inline Value on the same row. One
# character cell at the 1.27 mm font — wide enough that "C1 4.7uF" reads as
# two words, narrow enough that the pair still reads as ONE caption.
_INLINE_CAPTION_GAP_MM = 1.27


def _inline_caption_candidates(ref_box, row_y: float) -> list:
    """SR-1464: the two INLINE anchors for a Value beside its Reference — after
    it (left-justified, reading order) and before it (right-justified) — on
    the Reference's row, from the Reference's SHIP-frame box."""
    return [((ref_box[2] + _INLINE_CAPTION_GAP_MM, row_y), "left"),
            ((ref_box[0] - _INLINE_CAPTION_GAP_MM, row_y), "right")]


def _annotation_side_candidates(bb) -> list:
    """Deterministic candidate anchors for a repaired field: the four body
    sides at the first ring plus two extended rings (the ``ref_faithful_escape``
    fan), each in BOTH justifies; the parser-faithful pre-filter keeps
    whichever actually clears. (Before SR-1742 the emitter wrote the intent token
    verbatim, so under a combined 180° field angle the text grew the MIRRORED
    way and the "natural" justify pointed back across the body; the emitter now
    writes the token KiCad draws as the intent; both justifies stay in the fan
    so the candidate SET is unchanged.)"""
    from ..sch.text_layout import PROP_CLEARANCE, PROP_SEPARATION

    bx0, by0, bx1, by1 = bb
    cx, cy = (bx0 + bx1) / 2.0, (by0 + by1) / 2.0
    cands: list[tuple[tuple[float, float], str]] = []
    for mult in (0.0, 1.0, 2.0):
        step = PROP_CLEARANCE + PROP_SEPARATION * mult
        for (ax, ay), jnat in (
            ((bx1 + step, cy), "left"),    # right of body
            ((cx, by1 + step), "left"),    # below
            ((bx0 - step, cy), "right"),   # left
            ((cx, by0 - step), "left"),    # above
        ):
            for j in (jnat, ("right" if jnat == "left" else "left")):
                if ((ax, ay), j) not in cands:
                    cands.append(((ax, ay), j))
    return cands
