"""EXP-B — legibility-refinement pass.

A post-placement nudge pass that trades HPWL for legibility, driven by the
EXP-A area-weighted legibility cost. It runs LAST in ``run_on_spec`` (after
placement / pack / templates / decoupler-spread / power / label-slide /
crossing-reroute), so it is the final actor and cannot cascade into an earlier
stage — exactly the cascade-free contract the shipped label-slide and
joint-relocate passes use.

WHY this exists
---------------
The flat production lex is AREA-BLIND: a 10 mm² collision scores the same as a
0.06 mm² graze, and a large SAME-NET overlap is demoted to a single free
COSMETIC. So the HPWL-tight placer jams decoupling caps flush against their IC
body (the connecting wire then straddles the cap) and crowds multi-cap fans so
their stub wires + value labels overlap — defects the lex literally cannot see.
EXP-A built ``area_weighted_legibility_cost`` which DOES see them. This pass
USES it: it nudges caps to lower that cost.

THE GATE (the agreed policy)
----------------------------
Each nudge is a RIGID translation of a 2-terminal cap together with every glyph
attached to its pins (its body, the wires that end on its pins, its per-pin
labels / power symbols / no-connects). Rigid translation keeps net connectivity
(the moved endpoints stay coincident with the moved pins; the far end of each
attached wire stays put, so the wire just re-stretches — a clean stub move).

A candidate is ACCEPTED iff, against the REAL serialized + re-scored artifact:
  (a) it STRICTLY lowers ``area_weighted_legibility_cost``, AND
  (b) it does NOT raise lethal or HARD in the production lex (flat-lex
      SOFT/COSMETIC MAY rise — that is the whole point).
Otherwise it is REVERTED. The guard scores the serialized .kicad_sch (the
authoritative artifact, per CLAUDE.md), never the lossy in-mem pool.

HEURISTICS (candidate generation)
---------------------------------
  1. CAP MIN-CLEARANCE: push a decoupling cap whose body sits within
     ``cap_clearance_mm`` of (or overlapping) a foreign IC body OUTWARD, away
     from that body, so the cap isn't flush and the connecting wire stops
     straddling it.
  2. FAN SPREAD: for caps sharing the same nearest IC edge, offer lateral
     spread steps along that edge so their stub wires + value labels separate.
  3. GENERAL: any axis-aligned nudge step is a candidate; the cost gate decides.
The pass is greedy + iterative: it keeps applying the best accepted nudge until
no candidate improves (bounded iterations), so it can move a cap several grid
steps if each step strictly helps.
"""
from __future__ import annotations

import math
import os
import tempfile
from dataclasses import replace
from typing import Optional

from ...sch.boundary_score import (
    ViolationKind,
    build_critical_attach_plan,
    derive_critical_attachments,
    pin_xy_from_pool,
    score_pool,
)
from ...sch.geometry import body_world_bbox, pin_outward_unit, pin_world_position
from ...sch.placement.decoupler_snap import _looks_like_decoupler
from .._util import _emitted_pads
from ..diagnostics import Diagnostics
from ..ir import Axis as _Axis
from ..ir import Geometry, WireSeg
from ..layer0_invariants.legibility import (
    LegibilityWeights,
    area_weighted_legibility_cost,
)
from ..wire_stage import connectivity_veto, pin_census
from .refine_input_memo import ScoreInputMemo

_XY = tuple[float, float]
_BBox = tuple[float, float, float, float]
_GRID_MM = 1.27
_EPS = 1e-6

# SR-1865: the descent's score budget (see ``refine_for_legibility(max_scores=)``).
# A COUNT, not seconds, so the stop — and the sheet — never depends on box load.
# Set above everything the census uses: the most any of the 185 refine calls in the
# 101 goldens + knob/pair/rerun tiers made is 3 444 scores (p95 1 493, median 231),
# so no golden moves. The SR-1810 outlier rp2040_min__E_haiku makes ~5 800 per call
# (40 unconverged pass-1 iterations, then 96 labels in pass 2) and twice per build.
DEFAULT_MAX_SCORES: int | None = 4000
_DEFAULT = object()     # "use DEFAULT_MAX_SCORES", read at call time

# The SOFT glyph-crowding kinds this pass is allowed to descend on directly
# (the production scorer MEASURES these against the real pool — labels +
# PIN_TEXT — but the flat lex's SOFT slot is REPORT-ONLY in the gate, so the
# HPWL-tight placer never feeds them back). A cap whose stub wire / value label
# rakes the chip's pin-name column emits these; a rigid cap nudge that slides
# the stub off the pin band removes one. They are weighted so cheaply
# (wire_over_pin_text == 0.5 × a ~0.15 mm² graze ≈ 0.03) that the area-weighted
# cost alone can't see them under the much larger body/wire-overlap mass — so we
# count them explicitly and make them the PRIMARY descent objective.
_PIN_TEXT_SOFT_KINDS = frozenset({
    ViolationKind.WIRE_OVER_PIN_TEXT,
    ViolationKind.LABEL_OVER_PIN_TEXT,
})


def _pin_text_soft_count(score) -> int:
    """Count the SOFT pin-text-crowding violations in a production score."""
    return sum(1 for v in score.soft if v.kind in _PIN_TEXT_SOFT_KINDS)


def _snap(v: float) -> float:
    return round(v / _GRID_MM) * _GRID_MM


def _bbox_edge_gap(a: _BBox, b: _BBox) -> float:
    ax0, ay0, ax1, ay1 = a
    bx0, by0, bx1, by1 = b
    dx = max(ax0 - bx1, bx0 - ax1, 0.0)
    dy = max(ay0 - by1, by0 - ay1, 0.0)
    return math.hypot(dx, dy)


def _near(p: _XY, q: _XY, tol: float = 0.4) -> bool:
    return abs(p[0] - q[0]) <= tol and abs(p[1] - q[1]) <= tol


def _record_nudge(diag, ref, reason, d, capt1, soft1, cost1, lex1) -> None:
    """Diagnostics record for an ACCEPTED phase-1 cap nudge."""
    if diag is not None:
        diag.record(
            component="legibility_refine", subject=ref,
            decision="nudged", rule=reason,
            rationale=f"{reason} ({d[0]:+.2f},{d[1]:+.2f}) capt→{capt1} "
                      f"pin_text_soft→{soft1} cost→{cost1:.2f} lex {lex1}",
        )


class _RefinePass:
    """SR-1848 — the state ``refine_for_legibility`` threads through its stages.

    One instance per call: the inputs, the score memos, the caps and the running cost
    each pass improves. Fourteen of the closures are methods; ``_better`` stays nested
    inside pass 1, verbatim, because it reads ``cur_soft`` / ``cur_cost`` / ``cur_capt``
    as the loop rebinds them — a method would see only the last write-back.
    """

    def __init__(self, geometry, parts, catalog, circuit, lib_id_of, driven_power_nets,
                 weights, cap_clearance_mm, spread_mm, max_iters, exclude_refs,
                 caption_decrowd, align_constraints, diag, max_scores=None):
        # SR-1865: the score budget. ``n_scores`` counts every ``_score()``; once it
        # reaches ``max_scores`` no further CANDIDATE is scored (the pass-2 baseline
        # and the final report score still run, so the result is always measured).
        self.max_scores, self.n_scores, self.budget_exhausted = max_scores, 0, False
        self.p1_scores = 0
        # SR-2166: candidates refused only because they would draw a foreign power
        # glyph on a label's text (``count_power_glyph_on_label``).
        self.n_gol_vetoes = 0
        # SR-2845: candidates refused because they would move the cap's body into the
        # first stub tier of another part's placed power glyph.
        self.n_zone_vetoes = 0
        self._zone_vetoed: set = set()
        self.geometry, self.parts, self.catalog = geometry, parts, catalog
        self.circuit, self.lib_id_of = circuit, lib_id_of
        self.driven_power_nets, self.weights = driven_power_nets, weights
        self.cap_clearance_mm, self.spread_mm = cap_clearance_mm, spread_mm
        self.max_iters, self.exclude_refs = max_iters, exclude_refs
        self.caption_decrowd, self.align_constraints = caption_decrowd, align_constraints
        self.diag = diag
        self._SLIDE_MM = None
        self._align_lock = None
        self._ca_plan = None
        self._capt = None
        self._capt_active = None
        self._frame_memo = None
        self._gol = None
        self._input_memo = None
        self._hyg = None
        self._part_cache = None
        self._pin_net = None
        self._score_cache = None
        self.cap_refs = None
        self.cost0 = None
        self.cost1 = None
        self.costf = None
        self.cur_capt = None
        self.cur_cost = None
        self.cur_cuts = None
        self.cur_gol = None
        self.cur_soft = None
        self.cuts1 = None
        self.gate_ok = None
        self.hard0 = None
        self.lethal0 = None
        self.lex0 = None
        self.lex1 = None
        self.lexf = None
        self.n_accepted = None
        self.ow = None
        self.p = None
        self.p1_accepts = None
        self.p1_converged = None
        self.p1_iters = None
        self.pin_world = None
        self.soft0 = None
        self.soft1 = None
        self.softf = None

    def _out_of_budget(self) -> bool:
        """True — and recorded once — when the score budget has no candidate left.

        Deterministic by construction: it counts scores, never seconds, so the same
        spec stops at the same candidate on an idle box and on one at load 75."""
        if self.max_scores is None or self.n_scores < self.max_scores:
            return False
        if not self.budget_exhausted:
            self.budget_exhausted = True
            if self.diag is not None:
                self.diag.record(
                    component="legibility_refine", subject="(sheet)",
                    decision="budget_exhausted", rule="score_budget",
                    rationale=(f"stopped after {self.n_scores} scores "
                               f"(max_scores={self.max_scores}); the nudges accepted "
                               f"so far are kept"))
        return True

    def _gol_holds(self, gate_ok: bool, gol1: tuple, *, slots: tuple = (0, 1, 2)) -> bool:
        """SR-2166: ``gate_ok`` AND the nudge draws no MORE foreign power glyphs on
        label text than where the descent stands now (the current count, not the
        pass-start one — the SR-2154 lesson). Counts a refusal that this check alone
        made, for the stats probe."""
        if not gate_ok:
            return False
        # SR-2125 / #559: ``gol1`` is (glyph-on-label, label-inside-body,
        # label-text-past-its-box); the ``slots`` named may not rise.
        if any(gol1[i] > self.cur_gol[i] for i in slots):
            self.n_gol_vetoes += 1
            return False
        return True

    def _stub_zone_baseline(self, ref) -> tuple[frozenset, int]:
        """SR-2845: ``(ids of the glyphs riding ref, zones ref's body stands in)``
        before a nudge — see :mod:`refine_stub_zone`. Read BEFORE the cap moves:
        which glyphs ride it is decided against its present pins."""
        from .refine_stub_zone import zones_under
        pins_with_net = self.cap_pins_with_net(ref)
        riders = frozenset(id(ps) for ps in self.geometry.power_symbols
                           if self._glyph_rides(pins_with_net, ps.at, ps.net))
        return riders, zones_under(self.body_bbox(ref), self.geometry.power_symbols, riders)

    def _enters_stub_zone(self, ref, baseline, reason, d) -> bool:
        """SR-2845: has the nudge just applied put ``ref``'s body into MORE first-tier
        zones of other parts' power glyphs than ``baseline`` found it in? Those
        glyphs were placed before this pass and do not move with the cap, so the
        gate would score a sheet the later glyph passes then redraw."""
        from . import refine_stub_zone as _rsz
        if not _rsz.ENABLED:
            return False
        riders, zones0 = baseline
        zones1 = _rsz.zones_under(self.body_bbox(ref), self.geometry.power_symbols, riders)
        if zones1 <= zones0:
            return False
        self.n_zone_vetoes += 1
        key = (ref, reason, round(d[0], 2), round(d[1], 2))
        if self.diag is not None and key not in self._zone_vetoed:
            self._zone_vetoed.add(key)
            self.diag.record(
                component="legibility_refine", subject=ref, decision="vetoed",
                rule="power_stub_zone",
                rationale=(f"{reason} ({d[0]:+.2f},{d[1]:+.2f}) would stand "
                           f"{ref}'s body in {zones1} first-tier power-stub zone(s) "
                           f"of other parts' glyphs (was {zones0})"))
        return True

    def _caption_overlap_counts(self, pool, sc) -> tuple[int, int]:
        """``(caption × foreign defects, caption × caption)`` of the frame just
        scored — see :func:`sch.caption_overlaps.caption_overlap_counts`.

        SR-1956: this used to be the caption × caption pair count alone, so under
        ``caption_decrowd`` a nudge that took a caption off another caption and
        put it on a wire / body / label reported ``capt→0`` and read as the
        PRIMARY objective improving. The first slot now reads the scorer's own
        verdicts for the pairs it classifies (HARD ``label_over_annotation`` /
        ``annotation_over_foreign_body`` …) and may never rise, so that trade
        is a refusal, not a win. Both slots exclude a part's own
        Reference-on-Value stack (the final-emit de-stack owns it)."""
        from ...sch.caption_overlaps import caption_overlap_counts
        return caption_overlap_counts(pool, sc)

    def _score(self):
        """Serialize → parse → score the CURRENT geometry against the REAL
        production pool (labels + PIN_TEXT + power glyphs — the geometry the
        coarse ``PlaceNode.half`` placer never consulted). Returns
        ``(lex, pin_text_soft, cost)``; also updates ``_hyg['v']`` with the raw
        geometry-defect count of the same artifact (and ``_capt`` / ``_gol``)."""
        self.n_scores += 1    # SR-1865: what the budget counts (memo hits included)
        lex, soft, cost, self._hyg["v"], self._capt["v"], self._gol["v"] = (
            self._input_memo.answer(self.geometry, self.parts, self._score_frame))
        return lex, soft, cost

    def _score_frame(self) -> tuple:
        """:meth:`_score`, computed: ``(lex, pin_text_soft, cost, hygiene, captions,
        glyph-on-label)`` of the current geometry."""
        from ...sch.label_body_ink import count_label_inside_body, count_label_text_past_box
        from ...sch.obstacle_pool_from_geometry import build_pool_from_geometry
        from ...sch.pair_classify import count_power_glyph_on_label
        from ...sch.score_cache import frame_signature
        from .wire_hygiene import detect_wire_hygiene
        geometry, parts, catalog = self.geometry, self.parts, self.catalog
        circuit, driven_power_nets = self.circuit, self.driven_power_nets
        weights, _ca_plan, _capt = self.weights, self._ca_plan, self._capt
        _frame_memo, _hyg, _part_cache = self._frame_memo, self._hyg, self._part_cache
        _score_cache, _caption_overlap_counts = self._score_cache, self._caption_overlap_counts
        # In-memory honest pool (SR-197): build the SAME ObstaclePool + wire-segment
        # list directly from geometry, skipping the serialize→text→sexpr.loads→
        # build_pool_from_sch→parse_wire_segments round-trip that dominated the
        # refine wall (~40 s of the sonde_u pass — the biggest single bucket in the
        # SR-197 profile). build_pool_from_geometry reconstructs the exact synthetic
        # nodes the serializer emits and feeds them through the same _register_*
        # parsers, so every bbox/coord is byte-identical by construction.
        #
        # destack=False: this is an internal score-gated pass; keep annotation
        # placement byte-stable so the R4/R5 de-stack (a final-emit-only text move)
        # doesn't perturb the refine gate's lex comparison — matching the old
        # serialize(destack_annotations=False). Wires are read raw (the module never
        # snaps), matching the old snap_wires=False. with_segments returns the wire
        # segments (raw %.4f, degenerate dropped) exactly as parse_wire_segments did.
        pool, segs = build_pool_from_geometry(
            geometry, parts, catalog, driven_power_nets=driven_power_nets,
            destack=False, with_segments=True, part_cache=_part_cache)
        # S6-c-exact (SR-197): whole-frame exact-input memo. On a repeated pool
        # signature (revert re-scores / no-op frames) replay the cached
        # aggregates — byte-identical by purity of the score+cost+hygiene tail
        # in (pool, segs) — skipping score_pool + cost + hygiene entirely.
        _sig = None
        _cached = None
        if _frame_memo.active():
            _sig = frame_signature(pool, segs)
            _cached = _frame_memo.get(_sig)
            if _cached is not None and not _frame_memo.verify_due():
                _frame_memo.hits += 1
                return _cached
        # Critical-attach proximity (slice 3, canonicalize-at-entry repro):
        # without it the gate is BLIND to the attach HARD a nudge can create —
        # under canonical input order the clearance_y push moved crystal_
        # rotated's Cl1 from ~9 mm to ~16 mm off Y1 (oscillator threshold 12),
        # an unrecoverable CRITICAL_ATTACH_FAR no lever combo could clear.
        # Re-derive per score (CriticalAttach points are FROZEN at derive
        # time; the pool's pin map moves with every nudge).
        try:
            _ca = derive_critical_attachments(
                circuit.parts, circuit.nets, pin_xy_from_pool(pool),
                plan=_ca_plan)
        except Exception:
            _ca = None
        sc = score_pool(pool, detect_net_merge=True, critical_attachments=_ca,
                        cache=_score_cache)
        cost = area_weighted_legibility_cost(
            sc, pool, weights,
            pairs=_score_cache.overlaps.pairs(list(pool.iter_obstacles())))
        try:
            h = detect_wire_hygiene(pool=pool, segs=segs, gate_counts_only=True)
            _hyg["v"] = (h.wire_through_body + h.wire_on_body
                         + h.collinear_wire_overlap + h.wire_over_foreign_pin)
        except Exception:
            _hyg["v"] = 0
        try:
            _capt["v"] = _caption_overlap_counts(pool, sc)
        except Exception:
            _capt["v"] = (0, 0)
        # SR-2166: this frame runs with the ink ruler OFF (SR-1548), where a foreign
        # rail glyph drawn on a label's text is UNPRICED — yet ``diagnose`` reads
        # it LETHAL ``power_glyph_on_label``. Count that one kind with the
        # production rule so the gates can refuse a nudge that carries a cap's
        # glyph onto a label (dual_ldo under SR-2125: C3's GND onto VDD_3V3).
        # SR-2125: and a label's TEXT printed inside a compact body (a cap on the
        # label's own pin axis), which this frame demotes to a free structural
        # COSMETIC — pass 2 slid tps546c23's VOUT into C8 for a SOFT.
        # #559: and a part drawn over label text the boxes stop short of, which no
        # overlap cost can see (C1's plate over U2's VBUS on the #455 spec).
        self._gol["v"] = (count_power_glyph_on_label(pool), count_label_inside_body(pool),
                          count_label_text_past_box(pool))
        _result = (sc.lex_tuple(), _pin_text_soft_count(sc), cost.total,
                   _hyg["v"], _capt["v"], self._gol["v"])
        if _sig is not None:
            if _cached is not None:
                # Shadow gate: this was a hit forced through the full recompute.
                if _cached != _result:
                    raise AssertionError(
                        "FrameScoreMemo shadow: cached frame aggregates diverged "
                        "from full recompute")
                _frame_memo.hits += 1
            else:
                _frame_memo.put(_sig, _result)
        return _result

    # Per-cap pin world positions (for binding attached glyphs).
    def cap_pins(self, ref) -> list[_XY]:
        parts, catalog, lib_id_of = self.parts, self.catalog, self.lib_id_of
        pts: list[_XY] = []
        try:
            pads = catalog.pin_numbers(lib_id_of(parts[ref]))
        except Exception:
            pads = []
        for pad in pads:
            try:
                pts.append(pin_world_position(parts[ref], pad, catalog))
            except Exception:
                pass
        return pts

    def cap_pins_with_net(self, ref) -> list[tuple[_XY, object]]:
        """``[(pin world pt, spec net name or None), …]`` for ``ref``'s pads."""
        parts, catalog, lib_id_of = self.parts, self.catalog, self.lib_id_of
        _pin_net = self._pin_net
        out: list[tuple[_XY, object]] = []
        try:
            pads = catalog.pin_numbers(lib_id_of(parts[ref]))
        except Exception:
            pads = []
        for pad in pads:
            try:
                pt = pin_world_position(parts[ref], pad, catalog)
            except Exception:
                continue
            out.append((pt, _pin_net.get((str(ref), str(pad)))))
        return out

    def _glyph_rides(self, pins_with_net, at, net) -> bool:
        """Is a glyph at ``at`` naming ``net`` genuinely anchored to this cap?

        ``pins_with_net`` must be captured BEFORE the part is moved — the caller
        translates ``parts[ref]`` in place, so re-deriving pin positions here
        would compare the glyph against the cap's NEW tips and strand every
        legitimately-attached glyph.

        A nudge must drag only the glyphs that belong to the cap. Placement can
        transiently stack a FOREIGN pin on a cap pin, and a proximity-only drag
        then KIDNAPS that pin's glyph onto the cap's new tip — fusing the foreign
        net into whatever the cap pin carries. This is the SR-103 / tps59124 bug
        that was fixed for LABELS but never for POWER SYMBOLS: it is why
        tps546c23 emits a GND glyph on C3.1/VOUT and shorts GND to VOUT (SR-658).

        A pin whose net the spec does not name is treated as OWN (unknowable, and
        the historical behavior) so this cannot strand a legitimately-attached
        glyph on a pad the spec leaves out.
        """
        own = False
        for pp, pnet in pins_with_net:
            if not _near(at, pp):
                continue
            if pnet is None or pnet == net:
                own = True
        return own

    def body_bbox(self, ref) -> _BBox:
        parts, catalog, lib_id_of = self.parts, self.catalog, self.lib_id_of
        try:
            return body_world_bbox(parts[ref], lib_id_of(parts[ref]), catalog)
        except Exception:
            x, y = parts[ref].at_mm
            return (x - 2.5, y - 2.5, x + 2.5, y + 2.5)

    def pin_incl_bbox(self, ref) -> _BBox:
        """The part's boundary box ENCOMPASSING ITS PINS — body unioned with its
        pin tips. A 2-terminal cap's body (±0.76 mm) badly understates its real
        footprint; the pins reach ±3.81 mm. Spacing on this box (not the bare
        body) stops the descent from stacking caps so their pin lines / value
        labels overlap (the user-reported close-packed C1/C2/C3)."""
        cap_pins, body_bbox = self.cap_pins, self.body_bbox
        bb = body_bbox(ref)
        xs = [bb[0], bb[2]]
        ys = [bb[1], bb[3]]
        for px, py in cap_pins(ref):
            xs.append(px)
            ys.append(py)
        return (min(xs), min(ys), max(xs), max(ys))

    def _packs_pins_into_another_cap(self, ref) -> bool:
        """True if ``ref``'s pin-inclusive box overlaps ANY other cap's — i.e. the
        nudge packed two distinct caps so their pins collide. Distinct parts must
        never share footprint, regardless of net."""
        cap_refs, pin_incl_bbox = self.cap_refs, self.pin_incl_bbox
        me = pin_incl_bbox(ref)
        for other in cap_refs:
            if other == ref:
                continue
            ob = pin_incl_bbox(other)
            if not (me[2] <= ob[0] or ob[2] <= me[0]
                    or me[3] <= ob[1] or ob[3] <= me[1]):
                return True
        return False

    # Foreign multi-pin IC bodies a cap should keep clearance from.
    def ic_bodies(self) -> list[tuple[str, _BBox]]:
        parts, catalog, lib_id_of, p = self.parts, self.catalog, self.lib_id_of, self.p
        body_bbox = self.body_bbox
        out = []
        for r, p in parts.items():
            try:
                npins = len(catalog.pin_numbers(lib_id_of(p)))
            except Exception:
                npins = 0
            if npins >= 3:
                out.append((r, body_bbox(r)))
        return out

    def _translate_cap(self, ref, dx: float, dy: float) -> list:
        """Rigidly translate ``ref`` + every glyph attached to its pins by
        (dx, dy). Returns an undo list of (kind, obj, old_value) for revert."""
        geometry, parts, circuit = self.geometry, self.parts, self.circuit
        cap_pins, cap_pins_with_net = self.cap_pins, self.cap_pins_with_net
        _glyph_rides = self._glyph_rides
        pins = cap_pins(ref)
        # Captured BEFORE the part moves — the pin-net guard below needs the OLD
        # tips (see :func:`_glyph_rides`).
        pins_with_net = cap_pins_with_net(ref)
        undo = []
        # the part itself
        old_at = parts[ref].at_mm
        parts[ref] = replace(parts[ref], at_mm=(_snap(old_at[0] + dx), _snap(old_at[1] + dy)))
        undo.append(("part", ref, old_at))
        if ref in geometry.part_poses:
            old_pose = geometry.part_poses[ref]
            geometry.part_poses[ref] = ((parts[ref].at_mm), old_pose[1])
            undo.append(("pose", ref, old_pose))
        # wire endpoints coincident with a cap pin
        for i, w in enumerate(geometry.wires):
            na = any(_near(w.a, pp) for pp in pins)
            nb = any(_near(w.b, pp) for pp in pins)
            if na or nb:
                old = (w.a, w.b)
                w.a = (_snap(w.a[0] + dx), _snap(w.a[1] + dy)) if na else w.a
                w.b = (_snap(w.b[0] + dx), _snap(w.b[1] + dy)) if nb else w.b
                undo.append(("wire", w, old))
        # labels at a cap pin — NET-GUARDED (SR-103): drag only labels naming one
        # of the cap's OWN nets. Placement can transiently stack a FOREIGN pin
        # on a cap pin (tps59124: C7.2/GND landed exactly on R8.1/V5IN); a
        # proximity-only drag then KIDNAPS the foreign pin's label along with
        # the nudge, re-anchoring it on this cap's new tip — which name-fuses
        # the foreign net into whatever this pin carries (V5IN↔GND short) and
        # leaves the foreign pin dangling. The nudge itself is what SEPARATES
        # the stacked pins; the foreign label must stay behind on its own pin.
        # SR-845: the net test is BLIND to a SAME-net foreign pin. Placement can
        # stack two pins of the SAME net on one coordinate (lmr33630: C2.1
        # exactly on U1.2, both VIN), and the emitter then puts BOTH pins' labels
        # at that single point. `lab.net in cap_nets` says "mine" to both, so the
        # nudge carries U1.2's label off with the cap and leaves U1.2 with
        # nothing — on a label-only net (VIN has no wires at all) that is a hard
        # disconnect: unconnected-(U1-Pin_2-Pad2). The SR-103 guard only covered
        # the FOREIGN-net direction (fusion, a short); this is the same-net
        # direction (fission, a disconnect).
        #
        # ⚠ The nudge itself must still HAPPEN — it is what separates the stacked
        # pins, which is what SR-103 relies on (vetoing the nudge instead was
        # measured and breaks tps59124's netlist in both tiers: the foreign pins
        # never separate and the nets fuse). Only the OWNERSHIP is corrected:
        # drag a label with a known owner only when that owner is THIS part.
        # Unknown provenance (template / port / repair labels) keeps the old
        # net+proximity rule exactly, so nothing else moves.
        cap_nets = {n.name for n in circuit.nets
                    if any(r == ref for r, _pad in n.nodes)}
        for lab in geometry.labels:
            if not any(_near(lab.at, pp) for pp in pins):
                continue
            owner = getattr(lab, "owner", None)
            if owner is not None:
                if owner[0] != ref:
                    continue                    # another part's pin — leave it
            elif lab.net not in cap_nets:
                continue
            old = lab.at
            lab.at = (_snap(lab.at[0] + dx), _snap(lab.at[1] + dy))
            undo.append(("label", lab, old))
        # power symbols at a cap pin (move pin anchor, stub, and resolved sym) —
        # PIN-NET-GUARDED (SR-658), the same kidnapping the label branch above
        # guards against: a foreign GND glyph stacked on this cap's OUTPUT pin
        # must stay behind on its own pin, or the drag re-anchors it on the cap's
        # new tip and fuses GND into that net (tps546c23: GND↔VOUT, 26 pins).
        for ps in geometry.power_symbols:
            if _glyph_rides(pins_with_net, ps.at, ps.net):
                old = (ps.at, ps.sym_at, list(ps.stub))
                ps.at = (_snap(ps.at[0] + dx), _snap(ps.at[1] + dy))
                if ps.sym_at is not None:
                    ps.sym_at = (_snap(ps.sym_at[0] + dx), _snap(ps.sym_at[1] + dy))
                ps.stub = [(_snap(x + dx), _snap(y + dy)) for (x, y) in ps.stub]
                undo.append(("power", ps, old))
        # no-connects at a cap pin
        for i, nc in enumerate(list(geometry.no_connects)):
            if any(_near(nc, pp) for pp in pins):
                old = geometry.no_connects[i]
                geometry.no_connects[i] = (_snap(nc[0] + dx), _snap(nc[1] + dy))
                undo.append(("nc", i, old))
        return undo

    def _revert(self, undo: list) -> None:
        geometry, parts = self.geometry, self.parts
        for kind, obj, old in reversed(undo):
            if kind == "part":
                parts[obj] = replace(parts[obj], at_mm=old)
            elif kind == "pose":
                geometry.part_poses[obj] = old
            elif kind == "wire":
                obj.a, obj.b = old
            elif kind == "label":
                obj.at = old
            elif kind == "power":
                obj.at, obj.sym_at, obj.stub = old[0], old[1], old[2]
            elif kind == "nc":
                geometry.no_connects[obj] = old

    # --- candidate generation ------------------------------------------------
    def candidates_for(self, ref) -> list[tuple[float, float, str]]:
        """(dx, dy, reason) nudge candidates for one cap.

        Clearance is measured BODY→IC but the dominant dual_ldo/crystal defects
        are the cap's own label / value TEXT overlapping the IC's pin text (the
        cap body can be clear while its caption straddles the pin row). So we
        always offer an away-from-nearest-IC clearance push AND larger multi-grid
        steps; the cost gate keeps only the ones that strictly help, so being
        generous with candidates is safe (never accepted unless cost drops)."""
        cap_clearance_mm, spread_mm = self.cap_clearance_mm, self.spread_mm
        _align_lock, body_bbox, ic_bodies = self._align_lock, self.body_bbox, self.ic_bodies
        cands: list[tuple[float, float, str]] = []
        cb = body_bbox(ref)
        ccx = (cb[0] + cb[2]) / 2.0
        ccy = (cb[1] + cb[3]) / 2.0
        # nearest IC body — push AWAY from it (its center) along the dominant axis
        nearest = None
        nd = 1e9
        for ir, ib in ic_bodies():
            if ir == ref:
                continue
            g = _bbox_edge_gap(cb, ib)
            if g < nd:
                nd, nearest = g, ib
        if nearest is not None:
            icx = (nearest[0] + nearest[2]) / 2.0
            icy = (nearest[1] + nearest[3]) / 2.0
            ox, oy = ccx - icx, ccy - icy
            # clearance pushes: away from the IC along BOTH axes (sign = away),
            # at the clearance distance and at a single grid step (fine drop).
            sx = 1.0 if ox >= 0 else -1.0
            sy = 1.0 if oy >= 0 else -1.0
            for mult in (1.0, 2.0):
                cands.append((sx * cap_clearance_mm * mult, 0.0, "clearance_x"))
                cands.append((0.0, sy * cap_clearance_mm * mult, "clearance_y"))
        # spread + drop along both axes, both directions, a couple of step sizes
        for d in (spread_mm, -spread_mm, 2 * spread_mm, -2 * spread_mm):
            cands.append((d, 0.0, "spread_x"))
            cands.append((0.0, d, "spread_y"))
        for d in (_GRID_MM, -_GRID_MM):
            cands.append((d, 0.0, "drop_x"))
            cands.append((0.0, d, "drop_y"))
        # SR-864: drop the candidates that would move this cap ACROSS a row it is
        # holding. Every candidate is a pure-axis nudge, so this is exact — no
        # candidate is silently re-projected into something the descent did not
        # score. An empty lock leaves the list untouched (byte-identical).
        lock = _align_lock.get(ref)
        if lock:
            cands = [(dx, dy, why) for (dx, dy, why) in cands
                     if not ((dy and _Axis.Y in lock) or (dx and _Axis.X in lock))]
        return cands

    def _label_pin(self, lab) -> Optional[_XY]:
        """Outward axis of the pin this label sits on (None if not at a pin)."""
        ow, pin_world = self.ow, self.pin_world
        for tip, ow in pin_world:
            if _near(lab.at, tip, tol=0.6):
                return ow
        return None

    # Candidate generation per label, cheapest first:
    #   (1) ROTATION-ONLY at the SAME anchor (no slide, no stub wire) — a free
    #       re-orientation that points the label TEXT away from the pin-name zone.
    #       This is the only candidate that can strictly LOWER the SOFT slot,
    #       because it adds no connecting stub (sliding the anchor outward always
    #       drags a stub wire back across the pin tip, swapping a SOFT label-graze
    #       for a SOFT wire-graze — count-neutral).
    #   (2) OUTWARD SLIDE (with a same-net stub) at each rotation — kept as a
    #       fallback; it only passes the strict gate when the slide clears the
    #       overlap AND the stub it draws doesn't re-graze (rare, but free when it
    #       does, e.g. a label whose pin sits at a body corner).
    def _label_candidates(self, lab, ow) -> list:
        _SLIDE_MM = self._SLIDE_MM
        cands: list[tuple[_XY, float, bool]] = []  # (anchor, rotation, needs_stub)
        cur_rot = float(lab.rotation)
        for rot in (0.0, 90.0, 180.0, 270.0):
            if abs(rot - cur_rot) < 1e-6:
                continue
            cands.append((lab.at, rot, False))
        ox, oy = ow
        for slide in _SLIDE_MM:
            anchor = (_snap(lab.at[0] + ox * slide), _snap(lab.at[1] + oy * slide))
            if _near(anchor, lab.at, tol=_GRID_MM / 2.0):
                continue
            for rot in (cur_rot, 0.0, 90.0, 180.0, 270.0):
                cands.append((anchor, rot, True))
        return cands

    def setup(self):
        """Weights, the score memos, the critical-attach plan, the caps and the SR-864 axis locks."""
        from ...sch.obstacle_pool_from_geometry import PartRegistryCache
        from ...sch.score_cache import FrameScoreMemo, ScoreCache
        parts, circuit, weights = self.parts, self.circuit, self.weights
        exclude_refs, align_constraints = self.exclude_refs, self.align_constraints
        diag, _align_lock, _ca_plan = self.diag, self._align_lock, self._ca_plan
        _capt, _frame_memo, _hyg = self._capt, self._frame_memo, self._hyg
        _part_cache, _pin_net = self._part_cache, self._pin_net
        _score_cache, cap_refs, p = self._score_cache, self.cap_refs, self.p
        weights = weights if weights is not None else LegibilityWeights()

        # S6-a0/S6-a (SR-197): descent-lifetime memo for score_pool's connectivity
        # globals. The candidate loop scores near-identical frames back to back —
        # exact-input frames (no wire/anchor touched, revert re-scores) replay by
        # purity, and rigid k-glyph translations (the cap-nudge candidates this
        # very pass generates) adopt through the locality-test relabeling. Both
        # are bit-identical to a full recompute. Owned HERE, not module-global:
        # actors interleave within a run and must not share entries.
        _score_cache = ScoreCache()

        # S6-b1 (SR-197): descent-lifetime memo for build_pool_from_geometry's
        # per-part `_register_symbol` obstacles. A cap nudge moves one cap (+ a
        # few neighbors whose annotation overrides flip); every other part
        # re-emits byte-identical obstacles, so unmoved parts replay from cache
        # instead of re-parsing their synthetic node. Bit-identical by purity.
        _part_cache = PartRegistryCache()

        # S6-c-exact (SR-197): descent-lifetime exact-input memo of a WHOLE _score
        # frame's aggregates (lex, pin_text_soft, cost, hyg, capt), keyed on the
        # pool+segments signature. score_pool + area_weighted_legibility_cost +
        # hygiene + caption count are a pure function of (pool, segs), so a frame
        # whose signature exactly repeats — revert-to-baseline re-scores, no-op
        # frames — replays byte-identically, skipping the entire score tail (which
        # S6-a's ScoreCache does NOT: it only frees the connectivity globals). LRU
        # + adaptive self-disable on low-revert descents (byte-neutral).
        _frame_memo = FrameScoreMemo()
        self._input_memo = ScoreInputMemo()     # SR-3044: the same, before the build

        # Side-channel: the RAW geometry-defect count of the geometry _score() last
        # serialized — wire_through_body + wire_on_body + collinear + over_foreign_pin,
        # the exemption-free defects the production lex is BLIND to (it demotes
        # wire-through-own-body to cosmetic, and never counts the rest). The accept
        # gates reject a nudge that INCREASES this vs the running baseline, so the pass
        # can't trade a (lex-invisible) body cut / collinear double / pin rake for an
        # area win it CAN see. Computed off the SAME serialized artifact the invariant
        # tests use (detect_wire_hygiene) → no predicate mismatch.
        _hyg = {"v": 0}
        # Side-channel: the caption term of the geometry _score() last serialized —
        # ``(caption × foreign defects, caption × caption)``. The second slot is
        # Scope C's REAL defect: the dual_ldo C1/C2/C3 close-pack collides labels,
        # but each pair's overlap is sub-0.5 mm² so the production scorer DEMOTES it
        # to a free COSMETIC and the descent can't see it; counting raw overlap and
        # gating on it makes the visible label collision a PRIMARY descent target.
        # The first slot (SR-1956) is what the scorer says the captions are drawn ON
        # — a wire, a foreign body, a label — held as a veto (never rises), so the
        # descent may not clear a caption off a caption by putting it on foreign ink.
        _capt = {"v": (0, 0)}
        # SR-2166 side-channel: foreign power glyphs drawn on a label's text in the
        # geometry _score() last measured (the ink kind this frame cannot price).
        self._gol = {"v": (0, 0, 0)}

        # S5.3 (SR-197): the spec-walking half of derive_critical_attachments is a
        # pure function of the circuit (which never changes during the descent) —
        # build it ONCE here instead of on every _score call. Same try-guard as
        # the per-call derive below: on failure the plan stays None and derive
        # rebuilds it (or fails into its own except like before).
        try:
            _ca_plan = build_critical_attach_plan(circuit.parts, circuit.nets)
        except Exception:
            _ca_plan = None

        # --- which parts are movable decoupling caps -----------------------------
        cap_refs: list[str] = []
        for r, p in parts.items():
            if r in exclude_refs:                     # a motif (BypassCapRail) owns this cap
                continue
            role = getattr(p, "role", None)
            if role == "decoupling" or (role is None and _looks_like_decoupler(r, circuit.nets)):
                cap_refs.append(r)
        if not cap_refs:
            return {"n_accepted": 0}

        # (ref, pad) -> spec net name, so a drag can tell an OWN pin from a foreign
        # pin transiently stacked on it (SR-658).
        _pin_net: dict[tuple[str, str], str] = {}
        for _n in circuit.nets:
            for _r, _pad in _n.nodes:
                _pin_net[(str(_r), str(_pad))] = _n.name

        # --- SR-864: axes an alignment group forbids -------------------------------
        # Formed against the positions the descent STARTS from. That stays valid for
        # the whole descent precisely because the filter below only ever admits
        # free-axis nudges — the shared coordinate never changes, so the group can
        # never stop being formed underneath us.
        _align_lock: dict = {}
        if align_constraints:
            from ..align_groups import formed_groups, locked_axes
            _align_lock = locked_axes(formed_groups(
                align_constraints,
                {r: (p.at_mm[0], p.at_mm[1]) for r, p in parts.items()}))
            if diag is not None and _align_lock:
                for _r in sorted(set(_align_lock) & set(cap_refs)):
                    diag.record(
                        component="legibility_refine", subject=_r,
                        decision="constrained", rule="align_group_nudge",
                        rationale=(f"nudges restricted to the free axis — "
                                   f"{_r} holds an alignment group's shared "
                                   f"{sorted(a.value for a in _align_lock[_r])}"))
        self.weights, self._align_lock, self._ca_plan = weights, _align_lock, _ca_plan
        self._capt, self._frame_memo, self._hyg = _capt, _frame_memo, _hyg
        self._part_cache, self._pin_net = _part_cache, _pin_net
        self._score_cache, self.cap_refs, self.p = _score_cache, cap_refs, p

    def pass1_start(self):
        """Pass 1's baseline: the starting score and the running costs it descends from."""
        caption_decrowd, _capt = self.caption_decrowd, self._capt
        _capt_active, _hyg, cost0 = self._capt_active, self._hyg, self.cost0
        cur_capt, cur_cost, cur_cuts = self.cur_capt, self.cur_cost, self.cur_cuts
        cur_soft, hard0, lethal0, lex0 = self.cur_soft, self.hard0, self.lethal0, self.lex0
        n_accepted, soft0, _score = self.n_accepted, self.soft0, self._score
        lex0, soft0, cost0 = _score()
        lethal0, hard0 = lex0[0], lex0[1]
        cur_soft = soft0
        cur_cost = cost0
        cur_capt = _capt["v"]  # caption (foreign, caption) baseline — the PRIMARY descent target
        cur_cuts = _hyg["v"]   # raw geometry-defect baseline (a nudge must not increase it)
        self.cur_gol = self._gol["v"]   # SR-2166: glyph-on-label baseline (never raised)
        n_accepted = 0
        # The caption-overlap term is opt-in (``caption_decrowd``). When ON it is a
        # strict NON-INCREASING constraint on the caption pair ``(foreign, caption)``
        # from its START value (held in ``cur_capt``, compared lexicographically):
        # the descent may NOT accept a nudge that raises caption overlaps above
        # where it began. Scope C's defect (dual_ldo's
        # close-packed cap labels) is CREATED by this very pass — the area-blind cost
        # descent piles the caps' Reference/Value text for cost gains (measured: capt
        # 0→2 over the run). Holding the count at-or-below its start (0 for dual_ldo)
        # stops the descent piling them, so the final layout is caption-clean. When OFF
        # (the default) the term is INERT — the descent runs the EXACTLY ORIGINAL
        # (pin_text_soft, cost) objective, so every default build stays BYTE-IDENTICAL.
        # (Folding it into the shared descent unconditionally perturbs all 8.)
        _capt_active = caption_decrowd
        self._capt_active, self.cost0, self.cur_capt = _capt_active, cost0, cur_capt
        self.cur_cost, self.cur_cuts, self.cur_soft = cur_cost, cur_cuts, cur_soft
        self.hard0, self.lethal0, self.lex0, self.n_accepted = hard0, lethal0, lex0, n_accepted
        self.soft0 = soft0

    def pass1(self):
        """Pass 1: nudge each cap along its candidates while the lex/soft/caption cost improves."""
        geometry, parts, catalog = self.geometry, self.parts, self.catalog
        lib_id_of, max_iters, diag = self.lib_id_of, self.max_iters, self.diag
        _capt, _capt_active, _hyg = self._capt, self._capt_active, self._hyg
        cap_refs, cost1, cur_capt = self.cap_refs, self.cost1, self.cur_capt
        cur_cost, cur_cuts, cur_soft = self.cur_cost, self.cur_cuts, self.cur_soft
        cuts1, gate_ok, hard0, lethal0 = self.cuts1, self.gate_ok, self.hard0, self.lethal0
        lex1, n_accepted, p1_accepts = self.lex1, self.n_accepted, self.p1_accepts
        p1_converged, p1_iters, soft1 = self.p1_converged, self.p1_iters, self.soft1
        _score, _packs_pins_into_another_cap = self._score, self._packs_pins_into_another_cap
        _translate_cap, _revert = self._translate_cap, self._revert
        candidates_for = self.candidates_for
        # The descent objective is the LEXICOGRAPHIC triple (caption_overlap,
        # pin_text_soft, cost) when ``_capt_active``, else the original
        # (pin_text_soft, cost): a nudge is accepted iff it does not RAISE any active
        # component and STRICTLY lowers at least one — lethal/HARD held at-or-below
        # their start. CAPTION_OVERLAP is itself the pair ``(caption × foreign
        # defects, caption × caption)`` (SR-1956): the second is the gold-faithful
        # Scope-C defect (close-packed cap Reference/Value labels collide; each pair's
        # overlap is sub-0.5 mm² so the production scorer demotes it to a free COSMETIC
        # the cost term is blind to) and is the objective that ranks FIRST; the first
        # is what the scorer says a caption is drawn ON, held as a veto (never rises)
        # so the descent cannot clear a caption off a caption by putting it on a
        # wire, a body or a label and report the win. PIN_TEXT_SOFT (the production
        # scorer measures it against the real label/PIN_TEXT pool, but the flat lex's
        # SOFT slot is report-only) is the
        # secondary target; cost is the final tiebreak (so a pure straddle-relief nudge
        # that leaves both counts flat is still taken). None may rise.
        def _better(capt1: tuple[int, int], soft1: int, cost1: float) -> bool:
            if _capt_active:
                # SR-1956: a VETO, not an objective — a nudge may never leave a
                # caption drawn on foreign ink where the scorer saw none. Ranking
                # the slot as the primary objective instead was measured on the
                # shipped tps546c23 (the one golden the lever reaches): it re-ran
                # the whole descent from a different first nudge and shipped an
                # eyeball-lens LETHAL (three GND glyphs on the VIN label column)
                # for four struck-label HARDs cleared.
                if capt1[0] > cur_capt[0]:
                    return False
                if capt1[1] > cur_capt[1]:
                    return False
                if capt1[1] < cur_capt[1]:
                    return True
            if soft1 > cur_soft:
                return False
            if soft1 < cur_soft:
                return True
            return cost1 < cur_cost - _EPS

        # PROBE (reversible, SR-188 quality-at-scale): PHASE-1 convergence counters.
        # Pure locals; dumped only when KICAD_MCP_REFINE_STATS_FILE is set.
        p1_iters = 0
        improved = False
        for _ in range(max_iters):
            p1_iters += 1
            improved = False
            # Sort caps for determinism; try each cap's candidates, accept the first
            # strict improvement, then restart the outer loop (greedy descent).
            _conn0 = pin_census(geometry, parts, catalog, lib_id_of)   # SR-1638 contract
            for ref in sorted(cap_refs):
                _zone0 = self._stub_zone_baseline(ref)     # SR-2845, before any move
                for dx, dy, reason in candidates_for(ref):
                    if abs(dx) < _EPS and abs(dy) < _EPS:
                        continue
                    if self._out_of_budget():
                        break
                    undo = _translate_cap(ref, dx, dy)
                    if self._enters_stub_zone(ref, _zone0, reason, (dx, dy)):
                        _revert(undo)   # a chip's glyph fan is not room for a cap
                        continue
                    if connectivity_veto(_conn0, geometry, parts, catalog, lib_id_of,
                                         diag=diag, subject=ref, reason=reason):
                        _revert(undo)   # a legibility move may not leave a pin bare
                        continue
                    lex1, soft1, cost1 = _score()
                    cuts1 = _hyg["v"]
                    capt1 = _capt["v"]
                    # SR-2154: pass 1 holds LETHAL/HARD at the PASS START, not the
                    # current count — a bounded exploration, on purpose. The
                    # current-count variant was measured (101 goldens, main
                    # 54e271a1): a strict greedy descent stalls higher and ships
                    # worse (adp5052 HARD 0->1; ltm4644 ends refine at HARD 3 vs 2).
                    gate_ok = self._gol_holds((
                        lex1[0] <= lethal0
                        and lex1[1] <= hard0
                        and _better(capt1, soft1, cost1)
                        # never pack this cap's pins into another cap's footprint
                        # (pin-inclusive non-overlap floor; the cost/soft metrics are
                        # area-blind to it).
                        and not _packs_pins_into_another_cap(ref)
                        # never slide a cap onto an already-routed same-net trunk (the
                        # scorer demotes the resulting wire-through-body to cosmetic).
                        and cuts1 <= cur_cuts
                    # SR-2125: the glyph-on-label slot only. Gating pass 1's cap
                    # nudges on label-inside-body too re-laid adp5052 and ltm4644
                    # and flipped ltm4644's selected combo to a sheet with one
                    # more ink HARD and a caption over its own cap (measured
                    # 2026-11-01); the defect it targets is pass 2's label slide.
                    # #559: the third slot is gated here: it counts only what the cost
                    # is blind to, so adp5052 and ltm4644 stay as they are. Two-pin leads
                    # through a label (``lead_through_label``) are NOT counted: that
                    # re-lays four goldens and #455 does not need it.
                    ), self._gol["v"], slots=(0, 2))
                    if gate_ok:
                        cur_soft = soft1
                        cur_cost = cost1
                        cur_capt = capt1
                        cur_cuts = cuts1
                        self.cur_gol = self._gol["v"]
                        n_accepted += 1
                        improved = True
                        _record_nudge(diag, ref, reason, (dx, dy), capt1, soft1, cost1, lex1)
                        break  # accept; re-evaluate from scratch
                    else:
                        _revert(undo)
                if improved or self.budget_exhausted:
                    break
            if not improved or self.budget_exhausted:
                break
        # False ⇒ hit max_iters (or the SR-1865 score budget) still improving (churn)
        p1_converged = not improved and not self.budget_exhausted
        p1_accepts = n_accepted
        self.cost1, self.cur_capt, self.cur_cost = cost1, cur_capt, cur_cost
        self.cur_cuts, self.cur_soft, self.cuts1 = cur_cuts, cur_soft, cuts1
        self.gate_ok, self.lex1, self.n_accepted = gate_ok, lex1, n_accepted
        self.p1_accepts, self.p1_converged, self.p1_iters = p1_accepts, p1_converged, p1_iters
        self.p1_scores = self.n_scores
        self.soft1 = soft1

    def pass2_pins(self):
        """Pass 2's pin geometry: every pin tip and its outward axis."""
        parts, catalog = self.parts, self.catalog
        _SLIDE_MM, ow, p, pin_world = self._SLIDE_MM, self.ow, self.p, self.pin_world
        # --- PHASE 2: net-label slide off PIN_TEXT (score-gated, revert-on-regress)
        # The cap nudges above can't touch a net LABEL anchored at a chip / connector
        # pin whose text rakes that pin's name text (bq25622 STAT_DRV-over-'STAT',
        # signal_bus D0..D3-over-Pin_N, opamp PINV-over-Pin_3) — those are big-area
        # SOFT label_over_pin_text, and the label belongs to a multi-pin part this
        # pass never moves. A net label binds electrically anywhere its anchor sits on
        # a wire of its net, so it can be SLID outward from its pin along the pin's
        # outward axis with a same-net stub wire pin→new-anchor (ERC preserved), which
        # walks the label's text out of the pin-name zone. Each slide is gated on the
        # SAME real-pool (pin_text_soft, cost) objective + lethal/HARD hold, and
        # REVERTED on any regression — so it strictly lowers the crowded fixtures'
        # report-only SOFT slot or does nothing. Determinism: labels iterated in their
        # stable geometry order; candidate slides in a fixed ascending sequence.
        _SLIDE_MM = (2.54, 5.08, 7.62, 3.81, 6.35)

        # Bind each label to the pin tip it sits on (gives the outward slide axis).
        pin_world: list[tuple[_XY, _XY]] = []   # (tip, outward)
        for r, p in parts.items():  # noqa: PERF102 — verbatim (SR-1848)
            try:
                pads = _emitted_pads(p, catalog)   # SR-1861: no sibling-unit phantoms
            except Exception:
                pads = []
            for pad in pads:
                try:
                    tip = pin_world_position(p, pad, catalog)
                    ox, oy = pin_outward_unit(p, pad, catalog)
                except Exception:
                    continue
                # axis-quantize the outward direction (labels slide on-axis)
                if abs(ox) >= abs(oy):
                    ow = (1.0 if ox >= 0 else -1.0, 0.0)
                else:
                    ow = (0.0, 1.0 if oy >= 0 else -1.0)
                pin_world.append((tip, ow))
        self._SLIDE_MM, self.ow, self.p, self.pin_world = _SLIDE_MM, ow, p, pin_world

    def pass2(self):
        """Pass 2: slide net labels along their pin's outward axis to clear what pass 1 left."""
        geometry, diag, _hyg, cost1 = self.geometry, self.diag, self._hyg, self.cost1
        costf, cur_cost, cur_cuts = self.costf, self.cur_cost, self.cur_cuts
        cur_soft, cuts1, gate_ok, hard0 = self.cur_soft, self.cuts1, self.gate_ok, self.hard0
        lethal0, lex1, lexf, n_accepted = self.lethal0, self.lex1, self.lexf, self.n_accepted
        ow, soft1, softf, _score = self.ow, self.soft1, self.softf, self._score
        _label_pin, _label_candidates = self._label_pin, self._label_candidates
        # Phase-2 gate is STRICTER than phase-1: a label slide must LOWER the SOFT
        # lex slot and must NOT raise the COSMETIC slot. (Phase-1 cap nudges are
        # allowed their documented SOFT/COSMETIC-for-cost trades; a label slide that
        # merely swaps a SOFT label-graze for several COSMETIC wire-grazes — the
        # signal_bus stub-graze cascade — is NOT a win, so it is rejected here.) Track
        # the current full lex so the slide is judged against where we actually are.
        cur_lex = _score()[0]

        for lab in list(geometry.labels):
            ow = _label_pin(lab)
            if ow is None:
                continue
            pin = lab.at
            improved_lab = False
            for anchor, rot, needs_stub in _label_candidates(lab, ow):
                if self._out_of_budget():
                    break
                old_at, old_rot = lab.at, lab.rotation
                lab.at, lab.rotation = anchor, rot
                stub = None
                if needs_stub and not _near(anchor, pin, tol=_GRID_MM / 2.0):
                    stub = WireSeg(a=pin, b=anchor, net=lab.net)
                    geometry.wires.append(stub)
                lex1, soft1, cost1 = _score()
                cuts1 = _hyg["v"]
                gate_ok = self._gol_holds((
                    # SR-2154: against the CURRENT lex, like SOFT/COSMETIC — the
                    # pass-1 start let a slide put back a HARD pass 1 had cleared.
                    lex1[0] <= min(lethal0, cur_lex[0])
                    and lex1[1] <= min(hard0, cur_lex[1])
                    and lex1[2] < cur_lex[2]        # strictly fewer SOFT
                    and lex1[3] <= cur_lex[3]       # never more COSMETIC
                    # a slid label's new stub must not cut a cap body (scorer-demoted).
                    and cuts1 <= cur_cuts
                ), self._gol["v"])
                if gate_ok:
                    cur_lex = lex1
                    self.cur_gol = self._gol["v"]
                    cur_soft = soft1
                    cur_cost = cost1
                    cur_cuts = cuts1
                    n_accepted += 1
                    improved_lab = True
                    if diag is not None:
                        diag.record(
                            component="legibility_refine", subject=lab.net,
                            decision="label_slid", rule="label_off_pin_text",
                            rationale=f"{lab.net} → anchor {anchor} rot {rot} "
                                      f"(stub={stub is not None}) SOFT→{lex1[2]} lex {lex1}",
                        )
                    break
                # revert this candidate (restore label + drop any stub we appended)
                lab.at, lab.rotation = old_at, old_rot
                if stub is not None:
                    try:
                        geometry.wires.remove(stub)
                    except ValueError:
                        pass
            _ = improved_lab
            if self.budget_exhausted:
                break

        lexf, softf, costf = _score()
        self.cost1, self.costf, self.cur_cost, self.cur_cuts = cost1, costf, cur_cost, cur_cuts
        self.cur_soft, self.cuts1, self.gate_ok, self.lex1 = cur_soft, cuts1, gate_ok, lex1
        self.lexf, self.n_accepted, self.ow, self.soft1 = lexf, n_accepted, ow, soft1
        self.softf = softf

    def finish(self):
        """The (opt-in) stats file and the report."""
        geometry, max_iters, cap_refs = self.geometry, self.max_iters, self.cap_refs
        cost0, costf, lex0, lexf = self.cost0, self.costf, self.lex0, self.lexf
        n_accepted, p1_accepts = self.n_accepted, self.p1_accepts
        p1_converged, p1_iters, soft0 = self.p1_converged, self.p1_iters, self.soft0
        softf = self.softf
        # PROBE dump (env-gated, append-only side file; never touches the return
        # contract or geometry — byte-identical when the env var is unset).
        import os as _os
        _stats_path = _os.environ.get("KICAD_MCP_REFINE_STATS_FILE")
        if _stats_path:
            import json as _json
            with open(_stats_path, "a") as _f:
                _f.write(_json.dumps({
                    "max_iters": max_iters,
                    "p1_iters": p1_iters,
                    "p1_converged": p1_converged,
                    "p1_accepts": p1_accepts,
                    "p2_accepts": n_accepted - p1_accepts,
                    "n_caps": len(cap_refs),
                    "n_labels": len(geometry.labels),
                    "lex_before": list(lex0),
                    "lex_after": list(lexf),
                    "cost_before": cost0,
                    "cost_after": costf,
                    "n_scores": self.n_scores,
                    "gol_vetoes": self.n_gol_vetoes,
                    "zone_vetoes": self.n_zone_vetoes,
                    "p1_scores": self.p1_scores,
                    "max_scores": self.max_scores,
                    "budget_exhausted": self.budget_exhausted,
                    "n_parts": len(self.parts),
                }) + "\n")
        from .. import run_stats as _run_stats
        from .. import work_bound
        _run_stats.bump("legibility_refine_runs")
        _run_stats.bump("legibility_refine_scores", self.n_scores)
        if self.budget_exhausted:
            _run_stats.bump("legibility_refine_budget_hits")
        work_bound.note(                                # SR-3114
            "legibility_refine", self.n_scores, self.max_scores,
            "full-sheet scores", bool(self.budget_exhausted))
        return {
            "n_accepted": n_accepted,
            "cost_before": cost0,
            "cost_after": costf,
            "pin_text_soft_before": soft0,
            "pin_text_soft_after": softf,
            "lex_before": lex0,
            "lex_after": lexf,
        }


def refine_for_legibility(
    geometry: Geometry,
    parts: dict,
    catalog,
    circuit,
    *,
    lib_id_of,
    driven_power_nets=frozenset(),
    weights: Optional[LegibilityWeights] = None,
    cap_clearance_mm: float = 2.54,
    spread_mm: float = 2.54,
    max_iters: int = 40,
    exclude_refs: frozenset = frozenset(),   # caps owned by a motif (BypassCapRail)
    caption_decrowd: bool = False,           # Scope C opt-in: add caption-box overlap
    # as the PRIMARY descent objective (clears close-packed cap Reference/Value label
    # collisions the area-blind cost demotes to free COSMETIC). Default OFF ⇒ the
    # descent is byte-identical to the original (pin_text_soft, cost) on every fixture
    # except where the caller turns it on (dual_ldo, the piled small-IC bank).
    # SR-864: the plan's ``AlignConstraint``s. A cap that belongs to a group the
    # solver actually projected may only be nudged ALONG the group's row/column;
    # candidates across it are dropped, so the descent keeps every win it can
    # still reach without silently un-aligning the bank. Empty (the default,
    # since ``align_rail_banks`` is opt-in) ⇒ byte-identical.
    align_constraints=(),
    diag: Optional[Diagnostics] = None,
    # SR-1865: the score budget — at most this many full scores, then the descent stops
    # and keeps what it accepted. ``_DEFAULT`` reads ``DEFAULT_MAX_SCORES`` at call
    # time; ``None`` is unbounded (``max_iters`` alone).
    max_scores=_DEFAULT,
) -> dict:
    """Nudge decoupling caps to lower the area-weighted legibility cost.

    Mutates ``geometry`` + ``parts`` in place. Returns a small report dict
    ``{n_accepted, cost_before, cost_after, lex_before, lex_after}``.

    ``lib_id_of(part) -> str`` resolves a part's library id (glue passes its
    ``_lib_id``). ``weights`` tunes the metric (defaults to EXP-A's).
    """
    r = _RefinePass(geometry, parts, catalog, circuit, lib_id_of, driven_power_nets, weights,
                    cap_clearance_mm, spread_mm, max_iters, exclude_refs, caption_decrowd,
                    align_constraints, diag,
                    max_scores=DEFAULT_MAX_SCORES if max_scores is _DEFAULT else max_scores)
    early = r.setup()
    if early is not None:
        return early
    r.pass1_start()
    r.pass1()
    r.pass2_pins()
    r.pass2()
    return r.finish()
