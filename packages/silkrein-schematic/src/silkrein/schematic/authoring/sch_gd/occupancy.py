"""The unified occupancy model — one live boundary set shared by every placer.

The recurring "1 step forward, 2 back" in sch_gd was fragmented boundary
detection: ~7 placement-time checkers each blind to some other stage's output,
while the only complete checker (the production scorer) runs last. Worse, the
checkers and the scorer use DIFFERENT geometry models for the same glyph — e.g.
the annotation placer modelled a power symbol with text extending along the pin
``outward`` axis, but the scorer hides GND text entirely and renders rail text
LATERALLY (see :func:`power_symbol_bbox`). So a placement the placer believed
clear collided in the scored file (the ``label_over_annotation`` HARD).

``Occupancy`` is the single source: a net- and key-tagged bbox set every placer
queries (:meth:`collides` / :meth:`segment_collides` / :meth:`count`), restricted
by a ``kinds`` set, with two exemptions. :func:`power_symbol_bbox` gives every
caller the SAME power-symbol footprint the scorer uses, so placement-time and
scoring-time geometry agree.

See ``design/sch_gd_occupancy_model_plan_2026-05-28.md``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from ..sch.label_geometry import (
    _GND_EXTENT_UNIT,
    _RAIL_EXTENT_UNIT,
    bboxes_for_power_symbol_rotations,
    is_rail_glyph,
)
from ..sch.power_symbols import (
    _bboxes_overlap,
    _segment_crosses_bbox,
    power_symbol_for,
)

_BBox = tuple[float, float, float, float]
_XY = tuple[float, float]


@dataclass
class Occupancy:
    """One live, shared boundary model that every placer/repositioner queries
    AND updates — so "placement respects boundaries" holds by construction, not
    by adding the Nth partial checker.

    Each entry is a net- and key-tagged bbox (wires/stubs are thin axis-aligned
    rects). A placer asks :meth:`collides` / :meth:`segment_collides` /
    :meth:`count` against the WHOLE set, restricted to a set of ``kinds`` and with
    two exemptions, then :meth:`add`/:meth:`add_segment`\\ s its result so the next
    placement respects it.

    Exemptions:

    * **same-net** — a glyph on net ``N`` may overlap entries on net ``N``: it
      *connects* to them (a VCC symbol may run along a VCC wire / stub).
    * **exempt-key** — the placer's OWN element. A power symbol's stub starts AT
      its own pin, so that one pin (tagged ``key=(ref, pad)``) is exempt; every
      OTHER pin — same-net or not — stays avoided. An annotation placer exempts
      its own part's BODY (``key=ref``) so the Reference/Value text may sit at the
      body edge while still avoiding every foreign body.

    Tagging convention:

    * **body** — ``net=None, key=ref`` → exempt only as the owner's own body.
    * **pin tip** — ``net=None, key=(ref, pad)`` → exempt only as the placer's own
      pin (NOT net-exempt: avoid every other pin, the foreign-pin rule).
    * **placed power glyph footprint** — ``net=None`` → avoided by ALL later
      symbols, even same-net (two GND triangles must not stack →
      dense_anchor_cluster).
    * **power stub / wire / label** — ``net=net`` → same-net exempt.
    * **subsystem title** — ``net=None, key=None`` → never exempt (fixed glyph).

    Determinism: ``items`` is iterated in insertion order.
    """

    items: list = field(default_factory=list)  # (bbox, net|None, key, kind)
    # Uniform spatial index over ``items`` (perf only): cell → item-indices in
    # insertion order. Two bboxes with positive overlap ALWAYS share a cell (their
    # integer cell-index ranges overlap), so a query restricted to the cells its
    # bbox spans sees EVERY truly-overlapping item — a superset that also includes
    # some same-cell non-overlappers, which every consumer (collides/count/cost/
    # segment_*) discards anyway (they contribute nothing to any/sum/count). Kept
    # out of eq/repr so Occupancy's value semantics are unchanged.
    _grid: dict = field(default_factory=dict, compare=False, repr=False)

    # SR-1062: the last ``_candidate_idxs`` answer, ``(generation, qbbox, idxs)``.
    # The annotation placer asks count/count/count/cost of ONE box back to back
    # (four identical grid walks per candidate); every ``add``/``clear`` bumps the
    # generation, so a served answer is always the one a fresh walk would give.
    _q_memo: list = field(default_factory=lambda: [-1, None, None],
                          compare=False, repr=False)
    _gen: int = field(default=0, compare=False, repr=False)
    # SR-2800: ``key → the key it stands with``. Pins of one part drawn on ONE point
    # (a USB-C receptacle's four GND pins) are one connection, so the glyph that
    # serves the point owns every one of them: exempting any member exempts all.
    # Empty on every sheet without such a stack ⇒ the checks below are unchanged.
    _alias: dict = field(default_factory=dict, compare=False, repr=False)

    _CELL = 5.08  # mm; performance knob only (not correctness) — matches score_pool

    def clear(self) -> None:
        """Drop every entry (and the spatial index) in place."""
        self.items[:] = []
        self._grid.clear()
        self._alias.clear()
        self._gen += 1

    def add(self, bbox: _BBox, *, net: Optional[str] = None,
            key: object = None, kind: str = "") -> None:
        bb = tuple(bbox)
        self._gen += 1
        idx = len(self.items)
        self.items.append((bb, net, key, kind))
        x0, y0, x1, y1 = bb
        _C = self._CELL
        g = self._grid
        for cx in range(int(min(x0, x1) // _C), int(max(x0, x1) // _C) + 1):
            for cy in range(int(min(y0, y1) // _C), int(max(y0, y1) // _C) + 1):
                g.setdefault((cx, cy), []).append(idx)

    def alias_keys(self, keys) -> None:
        """SR-2800: make ``keys`` one owner — an ``exempt_key`` naming any of them
        exempts the entries tagged with every other."""
        keys = list(keys)
        for k in keys:
            self._alias[k] = keys[0]

    def _own(self, k: object, exempt_key: object) -> bool:
        """Is the entry tagged ``k`` the placer's own (``exempt_key``, or a key
        aliased to it)?"""
        if k == exempt_key:
            return True
        al = self._alias
        if not al:
            return False
        try:
            return al.get(k, k) == al.get(exempt_key, exempt_key)
        except TypeError:                     # an unhashable key is never aliased
            return False

    def without_key(self, key: object) -> Occupancy:
        """A copy without the entries tagged ``key`` (insertion order kept) — a
        placer re-picking one glyph against everything else (SR-2275)."""
        out = Occupancy()
        out._alias = dict(self._alias)
        for bb, n, k, kind in self.items:
            if k != key:
                out.add(bb, net=n, key=k, kind=kind)
        return out

    def _candidate_idxs(self, qbbox: _BBox) -> list:
        """Item indices whose cell overlaps ``qbbox``, in INSERTION order (the sort
        restores it after gathering across cells). Insertion order is load-bearing
        for :meth:`cost`'s float sum — pruned items are non-overlapping (they'd add
        0.0), so summing the candidate subset in insertion order is byte-identical
        to summing all items in insertion order."""
        q = tuple(qbbox)
        memo = self._q_memo
        if memo[0] == self._gen and memo[1] == q:
            return memo[2]
        x0, y0, x1, y1 = q
        _C = self._CELL
        g = self._grid
        seen: set = set()
        for cx in range(int(min(x0, x1) // _C), int(max(x0, x1) // _C) + 1):
            for cy in range(int(min(y0, y1) // _C), int(max(y0, y1) // _C) + 1):
                for i in g.get((cx, cy), ()):
                    seen.add(i)
        out = sorted(seen)
        memo[0], memo[1], memo[2] = self._gen, q, out
        return out

    def add_segment(self, a: _XY, b: _XY, *, net: Optional[str] = None,
                    key: object = None, kind: str = "wire",
                    pad: float = 0.05) -> None:
        """Register an axis-aligned segment as a thin padded rect.

        Default ``pad=0.05`` matches ``make_wire_obstacle`` in
        :mod:`obstacle_pool` (0.05 mm per side → ~0.1 mm total thickness)
        so placement-time and scoring-time wire geometry agree.
        """
        x0, x1 = sorted((a[0], b[0]))
        y0, y1 = sorted((a[1], b[1]))
        self.add((x0 - pad, y0 - pad, x1 + pad, y1 + pad), net=net, key=key, kind=kind)

    def _relevant(self, net: Optional[str], exempt_key: object,
                  kinds: Optional[frozenset], qbbox: _BBox):
        """Yield the bboxes a placer on ``net`` (owning ``exempt_key``) must
        respect, restricted to ``kinds`` — and (perf) to items whose cell overlaps
        ``qbbox``. The grid restriction is a superset of the truly-overlapping items
        (see :attr:`_grid`), so every consumer's overlap test is unchanged."""
        items = self.items
        for i in self._candidate_idxs(qbbox):
            bb, n, k, kind = items[i]
            if kinds is not None and kind not in kinds:
                continue
            if net is not None and n is not None and n == net:
                continue                      # same-net: the glyph connects to it
            if exempt_key is not None and k is not None and self._own(k, exempt_key):
                continue                      # the placer's own element
            yield bb

    @staticmethod
    def _seg_bbox(a: _XY, b: _XY) -> _BBox:
        return (min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1]))

    def collides(self, bbox: _BBox, *, net: Optional[str] = None,
                 exempt_key: object = None,
                 kinds: Optional[frozenset] = None) -> bool:
        return any(_bboxes_overlap(bbox, bb)
                   for bb in self._relevant(net, exempt_key, kinds, bbox))

    def segment_collides(self, a: _XY, b: _XY, *, net: Optional[str] = None,
                         exempt_key: object = None,
                         kinds: Optional[frozenset] = None) -> bool:
        return any(_segment_crosses_bbox(a, b, bb)
                   for bb in self._relevant(net, exempt_key, kinds, self._seg_bbox(a, b)))

    def count(self, bbox: _BBox, *, net: Optional[str] = None,
              exempt_key: object = None,
              kinds: Optional[frozenset] = None) -> int:
        return sum(1 for bb in self._relevant(net, exempt_key, kinds, bbox)
                   if _bboxes_overlap(bbox, bb))

    def segment_count(self, a: _XY, b: _XY, *, net: Optional[str] = None,
                      exempt_key: object = None,
                      kinds: Optional[frozenset] = None) -> int:
        return sum(1 for bb in self._relevant(net, exempt_key, kinds, self._seg_bbox(a, b))
                   if _segment_crosses_bbox(a, b, bb))

    def cost(self, bbox: _BBox, *, net: Optional[str] = None,
             exempt_key: object = None,
             kinds: Optional[frozenset] = None) -> float:
        """Area-weighted, tier-aware overlap cost against entries in the pool.

        Returns the sum over all overlapping entries of
        ``overlap_area_mm2 × kind_weight``, where weights mirror the
        boundary scorer's tiering:

        * ``body``   — 10.0  (annotation_over_foreign_body is the worst kind)
        * ``power``  — 4.0   (power_symbol is a FAT glyph → HARD above threshold)
        * ``label``  — 4.0   (label_over_annotation is a FAT-box HARD)
        * ``title``  — 4.0   (title boxes are large → same FAT tier)
        * ``wire``   — 0.2   (thin 0.3 mm rect → usually sub-threshold cosmetic)
        * others     — 1.0   (ann, pwrstub, …)

        The calibration anchor is the scorer's
        ``DEFAULT_COSMETIC_AREA_THRESHOLD_MM2 = 0.5 mm²``: a single
        full-overlap with a body (area ≈ 3–5 mm² × weight 10 ≈ 30–50) is
        far above the cosmetic zone, while a wire graze (area ≈ 0.15 mm² ×
        weight 0.2 ≈ 0.03) is well below. The placer picks the candidate
        with the LOWEST cost, converting near-threshold FAT-box HARDs into
        cosmetic grazes by steering to a side where the overlap area is tiny.
        """
        _WEIGHTS = {
            "body":    10.0,
            "power":    4.0,
            "label":    4.0,
            "title":    4.0,
            "wire":     0.2,
        }
        total = 0.0
        x0, y0, x1, y1 = bbox
        items = self.items
        # Iterate grid candidates in INSERTION order: pruned (non-candidate) items
        # are non-overlapping (they'd add 0.0), so this reproduces the all-items
        # insertion-order sum EXACTLY — byte-identical float total.
        for i in self._candidate_idxs(bbox):
            bb, n, k, kind = items[i]
            if kinds is not None and kind not in kinds:
                continue
            if net is not None and n is not None and n == net:
                continue
            if exempt_key is not None and k is not None and self._own(k, exempt_key):
                continue
            # compute overlap area
            ox0 = max(x0, bb[0])
            oy0 = max(y0, bb[1])
            ox1 = min(x1, bb[2])
            oy1 = min(y1, bb[3])
            if ox1 <= ox0 or oy1 <= oy0:
                continue
            area = (ox1 - ox0) * (oy1 - oy0)
            total += area * _WEIGHTS.get(kind, 1.0)
        return total

    def overlap_area(self, bbox: _BBox, *, net: Optional[str] = None,
                     exempt_key: object = None,
                     kinds: Optional[frozenset] = None) -> float:
        """Raw (unweighted) overlap area in mm² of ``bbox`` against the pool,
        restricted to ``kinds`` with the standard same-net / own-key exemptions.

        Same byte-identity argument as :meth:`cost`: candidates come back in
        INSERTION order and every grid-pruned item is non-overlapping (it would
        add exactly 0.0), so the float total reproduces an all-items
        insertion-order scan bit-for-bit.
        """
        total = 0.0
        x0, y0, x1, y1 = bbox
        items = self.items
        for i in self._candidate_idxs(bbox):
            bb, n, k, kind = items[i]
            if kinds is not None and kind not in kinds:
                continue
            if net is not None and n is not None and n == net:
                continue
            if exempt_key is not None and k is not None and self._own(k, exempt_key):
                continue
            ox0 = max(x0, bb[0])
            oy0 = max(y0, bb[1])
            ox1 = min(x1, bb[2])
            oy1 = min(y1, bb[3])
            if ox1 > ox0 and oy1 > oy0:
                total += (ox1 - ox0) * (oy1 - oy0)
        return total


def power_symbol_bbox(net: str, anchor: _XY, *, rotation: int = 0) -> _BBox:
    """The power symbol's footprint EXACTLY as the production scorer sees it.

    sch_gd emits every power symbol at rotation 0 (the glyph carries its own
    up/down convention), so the scorer reads rotation 0 and uses the rot-0 entry
    of :func:`bboxes_for_power_symbol_rotations`. That model hides GND text (the
    triangle is unambiguous) and renders rail text LATERALLY — different in both
    extent and direction from the legacy ``_pwr_glyph_bbox`` (text along the pin
    ``outward``). Modelling power symbols with this here is what lets a placer's
    "clear" decision agree with the scored file (kills ``label_over_annotation``).
    """
    lib = power_symbol_for(net) or "power:GND"
    table = bboxes_for_power_symbol_rotations(net, anchor, lib_id=lib)
    return table.get(int(rotation) % 360, table[0])


def power_symbol_rotation_bboxes(net: str, anchor: _XY) -> list[_BBox]:
    """:func:`power_symbol_bbox` at 0, 90, 180 and 270 — one table, four reads."""
    lib = power_symbol_for(net) or "power:GND"
    table = bboxes_for_power_symbol_rotations(net, anchor, lib_id=lib)
    return [table.get(r, table[0]) for r in (0, 90, 180, 270)]


# --- rotation-aware "one geometry" (EXP-1) ----------------------------------
# The glue PLACER historically modelled a power glyph with text fanning along
# the pin ``outward`` axis (``_pwr_footprint``) — a NON-faithful box that the
# scorer never sees. The scorer + annotation placer + joint solver all use
# :func:`power_symbol_bbox`, whose extent is fixed by the net style at the
# EMITTED rotation. Aligning the placer means emitting each symbol at the
# rotation whose glyph body extends back along ``+outward`` (away from the
# part), so footprint-extent ∥ stub axis ∥ candidate-fan axis ∥ scored bbox.
#
# Extent direction per rotation (from bboxes_for_power_symbol_rotations):
#   GND-style:  0→+Y  90→+X  180→−Y  270→−X
#   rail-style: 0→−Y  90→−X  180→+Y  270→+X
# We pick the rotation whose extent unit-vector best matches ``outward``.
# SR-2230: the tables live in ``sch.label_geometry`` beside the bbox function they
# describe and the Value-text anchor the emitter derives from them — one source.
_GND_EXTENT = _GND_EXTENT_UNIT
_RAIL_EXTENT = _RAIL_EXTENT_UNIT


def glyph_extent_table(net: str) -> dict[int, _XY]:
    """Extent-direction table for the glyph the emitter would ACTUALLY draw on
    ``net`` (SR-412): derive the lib the same way the emit/model paths do
    (``power_symbol_for(net) or "power:GND"``) and dispatch the direction from
    THAT via ``is_rail_glyph`` — never from the ``is_rail_net`` name table,
    which disagrees for the 11 rail names ``POWER_SYMBOLS`` does not know
    (VBAT/VBUS/AVDD/…: name says rail-up, the emitted fallback is a GND-style
    glyph extending DOWN). One source for both the reserved keepout and the
    rotation pick, so they can never sit on opposite sides of the anchor."""
    lib = power_symbol_for(net) or "power:GND"
    return _RAIL_EXTENT if is_rail_glyph(lib) else _GND_EXTENT


def rotation_for_outward(net: str, outward: _XY) -> int:
    """The emit rotation whose power-glyph body extends along ``+outward``.

    Conventional cases are preserved: a GND pin facing DOWN (outward +Y) maps to
    rot 0 (triangle below the pin, "GND at bottom"); a rail pin facing UP
    (outward −Y) maps to rot 0 (up-arrow above the pin, "rail at top"). Lateral
    or inverted outward picks the matching 90/180/270 so the glyph still extends
    away from the body rather than perpendicular to the search axis.
    """
    ox, oy = outward
    table = glyph_extent_table(net)
    # Conservative gate (EXP-1 finding): only re-rotate when the conventional
    # rot-0 glyph would extend the body INTO the part (dot of rot-0 extent with
    # outward < 0 — the genuinely-backwards case, e.g. four_sided's top/bottom
    # pins). For conventional (dot>0) and LATERAL (dot==0) pins, keep rot 0:
    # rotating a lateral GND glyph swings its wide along-axis (4mm) sideways onto
    # adjacent IC bodies/annotations on dense GND banks (bq25622, dual_ldo),
    # raising HARD on the PROTECTED targets. dot==0 stays the conventional
    # GND-down / rail-up convention.
    ex0, ey0 = table[0]
    if ox * ex0 + oy * ey0 >= 0:
        return 0
    best_rot, best_dot = 0, -2.0
    for rot, (ex, ey) in table.items():
        dot = ox * ex + oy * ey
        if dot > best_dot:
            best_rot, best_dot = rot, dot
    return best_rot


# Plain net-label text-growth direction per emit rotation (justify=left), from
# ``bboxes_for_label_rotations``'s docstring:
#   rot 0 → +X,  rot 90 → -Y (up),  rot 180 → -X,  rot 270 → +Y (down)
# A label anchored at a pin tip must grow its text AWAY from the owning body,
# i.e. along the pin's ``outward`` axis. Picking the rotation whose text-extent
# unit-vector best matches ``outward`` keeps the glyph off the body — the fix
# for ``structural_pin_label`` (a left-justified rot-0 label on a left-side pin
# grows +X straight into the body).
_LABEL_TEXT_EXTENT = {
    0: (1.0, 0.0), 90: (0.0, -1.0), 180: (-1.0, 0.0), 270: (0.0, 1.0),
}


def rotation_for_label_outward(outward: _XY) -> int:
    """The emit rotation whose plain-label text extends along ``+outward``.

    ``outward`` is the pin's axis-quantized unit vector pointing away from its
    body. Returns 0/90/180/270 so the label's text grows off the body rather
    than back into it. NOTE (SR-192 S0): for HORIZONTAL labels KiCad ignores the
    180-vs-0 distinction and takes the direction from justify — pair this with
    ``justify_for_label_outward`` so a left-side label actually renders
    outward.

    NOTE: this is the INITIAL orientation only; net labels are forced HORIZONTAL
    (rot 0/180) at the very end by ``glue._horizontalize_net_labels`` (R3,
    gold-validated). The vertical 90/270 seed is kept here so the upstream
    placement passes (slide / refine / crossing-reroute) run byte-identically to
    before — the horizontalization is rotation-only and last-actor, so it never
    cascades into routing (which would otherwise produce wire_through_body)."""
    ox, oy = outward
    best_rot, best_dot = 0, -2.0
    for rot, (ex, ey) in _LABEL_TEXT_EXTENT.items():
        dot = ox * ex + oy * ey
        if dot > best_dot:
            best_rot, best_dot = rot, dot
    return best_rot


def justify_for_label_outward(outward: _XY) -> str:
    """The emit JUSTIFY whose plain-label text actually extends along
    ``+outward`` (SR-192 S0).

    KiCad renders a horizontal label's text direction from ``justify``, NOT
    rotation — rot 180 collapses to rot 0 (``bboxes_for_label_rotations``,
    sandbox-verified): justify=left extends +X at BOTH rot 0 and 180. So the
    rot-180 seed ``rotation_for_label_outward`` picks for a LEFT-side pin never
    flipped the text: every left-side pin-anchored plain label drew INWARD
    across its own pin text (the held-out ``label_over_pin_text`` c0 class —
    design/sch_gd_192_pin_side_density_table_2026-07-11.md §0.3).

    Mirrors the port-label Scope-D rule
    (``port_label._justify_rotation_for_outward``): a horizontal-outward pin
    with ``ox < 0`` (left side) needs ``justify=right`` so its text extends
    −X, outward. All other seeds return ``""`` (serializer default ``left``) —
    right-side labels already extend outward under justify=left, and vertical
    seeds (rot 90/270) are horizontalized last-actor by
    ``glue._horizontalize_net_labels``, whose behaviour S0 deliberately leaves
    byte-identical (the measured defect class is horizontal L-side labels
    only)."""
    ox, oy = outward
    if abs(ox) >= abs(oy) and ox < 0:
        return "right"
    return ""
