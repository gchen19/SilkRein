"""Unified obstacle pool for schematic emission.

Every emittable item — component bodies, library-defined pin-name
text, plain net labels, hierarchical / global labels, power symbols,
wire segments, free text, DNP callouts — registers a bounding-box
record to a single pool. Collision detection and resolution all flow
through it: adding a new kind of obstacle is a single registration
call, not a sweep through every separate pass.

Maps to the user architecture:

1. **Cluster by subsystem** — Phase A BSP packing feeds the pool
   per-subsystem region bboxes (registered as RIGID region tags).
2. **Boundary keepouts on every item** — *this module*. Every emit
   registers; ``would_collide`` is the single source of truth.
3. **Move items around to optimize net paths** — :func:`resolve` tries
   the legal moves implied by each item's :class:`Mutability`.
4. **Use labels instead of long nets to reduce traces** — the
   trace-vs-label optimizer consults the pool: if a drawn trace
   would overlap N existing obstacles vs. M for labels, pick the
   lower-cost option.

This module is the **data model + collision algebra**. Integration
points (emit functions, placer, trace_solver) live elsewhere and
import :class:`ObstaclePool` to register/query. The pool is
deliberately I/O-free so it's cheaply testable in isolation.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from enum import Enum
from typing import Iterable, Iterator, Optional

from .geometry import bbox_overlap

# ----------------------------------------------------------------
# Data model
# ----------------------------------------------------------------


class Kind(str, Enum):
    """What sort of emitted thing this obstacle represents.

    Order matters only for priority ties in the resolver — see
    :data:`KIND_PRIORITY` below. The names are deliberately the same
    strings the existing ``annotation_collisions`` module uses for
    ``AnnotationItem.kind`` so the two systems can interoperate
    during the migration window.
    """
    BODY = "body"
    PIN_TEXT = "pin_text"
    PIN_TIP = "pin_tip"
    PIN_STUB = "pin_stub"
    HIER_LABEL = "hier_label"
    GLOBAL_LABEL = "global_label"
    POWER_SYMBOL = "power_symbol"
    LABEL = "label"
    FREE_TEXT = "free_text"
    DNP_CALLOUT = "dnp_callout"
    WIRE_SEGMENT = "wire_segment"
    SUBSYSTEM_REGION = "subsystem_region"
    NO_CONNECT = "no_connect"


# Priority order — lower number "wins" (kept in place) when two
# obstacles collide. Bodies and pin-text are immovable so they get
# the highest priority numerically (0/1). Cross-sheet bonded labels
# come next, then the rest.
KIND_PRIORITY: dict[Kind, int] = {
    Kind.BODY: 0,
    Kind.PIN_TEXT: 0,
    Kind.PIN_TIP: 0,  # rigid pin connection point; audit-only, no resolver role
    Kind.PIN_STUB: 0,  # rigid pin LINE (body-edge→tip) keepout; audit-only
    Kind.SUBSYSTEM_REGION: 1,
    Kind.HIER_LABEL: 2,
    Kind.GLOBAL_LABEL: 3,
    Kind.POWER_SYMBOL: 4,
    Kind.LABEL: 5,
    Kind.WIRE_SEGMENT: 6,
    Kind.FREE_TEXT: 7,
    Kind.DNP_CALLOUT: 8,
    Kind.NO_CONNECT: 0,  # author-intent marker; immovable, treated like pin_text
}


class Mutability(Enum):
    """What kinds of moves the resolver may attempt on this obstacle
    when it collides with another.

    - :data:`RIGID` — never moves. Bodies, library-defined pin-name
      text, subsystem regions. They appear as obstacles for everything
      else but the resolver can't reposition them.
    - :data:`ANCHOR_LOCKED` — the (x, y) anchor is the wire-endpoint
      contract (moving it breaks ERC ``label_dangling`` or
      ``pin_not_connected``), but rotation is free. Plain labels,
      global_labels, power symbols.
    - :data:`HIER_PINNED` — anchor *and* rotation are both contractual
      (a hierarchical_label's arrow direction must point at the
      parent-sheet pin coord). Acts identically to RIGID for the
      resolver, but kept as a distinct enum so we can change the
      strategy later (e.g. negotiate parent-sheet pin moves).
    - :data:`FULLY_MUTABLE` — both axes free. Free text, DNP
      callouts. The resolver may shift along cardinals and rotate.
    - :data:`WIRE_ROUTED` — the endpoints are anchored (each is a
      pin tip or another item's coord) but the wire's *path* between
      them is re-routable. Owned by the trace router; this pool
      treats them as inert obstacles unless a path-rewrite call is
      explicitly requested.
    """
    RIGID = "rigid"
    ANCHOR_LOCKED = "anchor_locked"
    HIER_PINNED = "hier_pinned"
    FULLY_MUTABLE = "fully_mutable"
    WIRE_ROUTED = "wire_routed"


@dataclass(frozen=True)
class Obstacle:
    """One registered item in the pool.

    ``bbox`` is the *current* rendered footprint in world (mm)
    coordinates. ``anchor`` is the connection point (wire endpoint
    for labels, body centre for parts, segment midpoint for wires);
    the resolver uses it to compute candidate moves.

    ``bbox_at_rotation`` is optional: items that support rotation
    populate a ``{0: bbox, 90: bbox, 180: bbox, 270: bbox}`` table so
    the resolver doesn't have to re-derive each candidate's footprint
    on the fly. If omitted, the resolver assumes rotation isn't free
    for this item (regardless of :data:`Mutability`).
    """
    uuid: str
    kind: Kind
    name: str
    anchor: tuple[float, float]
    bbox: tuple[float, float, float, float]
    rotation_deg: int = 0
    mutability: Mutability = Mutability.RIGID
    priority: int = field(default=99)
    bbox_at_rotation: Optional[dict[int, tuple[float, float, float, float]]] = None
    # Optional FAITHFUL rendered-glyph bbox for visualisation only (the debug
    # overlay draws this when present). ``bbox`` above stays the perceptual,
    # scorer-calibrated footprint; ``render_bbox`` reproduces what KiCad actually
    # draws (true glyph width + cap/descender, upright at 180/270). Never read by
    # the scorer; not part of pool equality / parity. See
    # ``label_geometry.faithful_text_bbox`` + ``obstacle_pool_debug``.
    render_bbox: Optional[tuple[float, float, float, float]] = None
    # Library id for power symbols (``power:GND``, ``power:PWR_FLAG``, …).
    # Empty for everything else. Lets net-aware checks distinguish a
    # net-naming rail/GND symbol from a positional PWR_FLAG (which adopts
    # whatever net it's placed on and must NOT contribute a net color).
    lib_id: str = ""
    # Text justification for label-class obstacles ("left"/"right"; "" for
    # everything else). KiCad renders a horizontal label's text direction
    # from justify, not rotation (180 collapses to 0), so the direction-aware
    # checks (SR-192 S3 own-pin pad-only exemption) need it to split the bbox
    # into text zone vs connection-pad strip. Set by
    # ``obstacle_pool_parser._register_label``; never affects pool geometry.
    justify: str = ""
    # SR-3146: how far a plain label's text is LIFTED off its anchor line, toward
    # the glyph tops — ``(justify … bottom)`` draws the text above its wire, not
    # along it. 0.0 for every label the emitter wrote before SR-3146. The bbox is
    # already shifted by it; ``label_struck_by_own_wire`` shifts its ink band.
    lift_mm: float = 0.0
    # SR-1560: the sub-rectangle of ``bbox`` that actually carries INK when the bbox
    # is a FRAME rather than a fill — a ``(text_box …)`` registers its whole
    # bordered box as the keepout, but the only ink inside it is the header line
    # at the top-left; the border is a stroke a glyph beside it never touches.
    # ``None`` means the whole bbox is ink (every other kind). Read by the
    # ink-pricing scorer rules (``label_over_annotation``); never by the pool's
    # collision queries, so registering it changes no placement.
    ink_bbox: tuple[float, float, float, float] | None = None
    # SR-1802: the band the stroke font's GLYPHS actually ink, for a text obstacle
    # whose ``bbox`` is a PADDED KEEPOUT rather than a frame — a symbol field's
    # Reference/Value box is ``n·0.85·font + 0.3`` wide by ``1.1·font + 0.3``
    # tall, and KiCad draws the glyphs ~0.4 font inside its leading edge and
    # ~0.1/0.2 mm inside the top/bottom. ``None`` means "no tighter band known"
    # (every non-field kind). Always a SUBSET of ``bbox`` when set, so an
    # ink-reading rule can only drop a finding, never invent one. Read by the
    # ink-pricing scorer rules; never by the pool's collision queries, so
    # registering it changes no placement.
    glyph_ink_bbox: tuple[float, float, float, float] | None = None
    # SR-2419: a BODY's drawn strokes in world coords (``body_ink`` shapes), when
    # the library symbol declared any — ``bbox`` is their union, and
    # ``Device:LED``'s emission arrows put an empty corner in it. Read by the
    # ink-pricing label × body rule only (text counts as inside the body when
    # it touches a stroke or sits in a closed outline); never by the pool's
    # collision queries, so registering it changes no placement. ``None`` means
    # "no strokes known": the rule prices the bbox, as before.
    ink_shapes: tuple | None = None
    # #559: a global / hierarchical label's ``(shape …)`` token ("" for every other
    # kind): how far its outline reaches past its text. Read by
    # ``label_text_ink.label_ink_zone`` only; the bbox keeps the widest shape's keepout.
    flag_shape: str = ""

    def __post_init__(self) -> None:
        # Auto-assign priority from KIND_PRIORITY if the caller left it
        # at the default sentinel. Done via object.__setattr__ because
        # the dataclass is frozen.
        if self.priority == 99:
            object.__setattr__(self, "priority", KIND_PRIORITY.get(self.kind, 99))

    @property
    def can_rotate(self) -> bool:
        if self.mutability in (Mutability.RIGID, Mutability.HIER_PINNED):
            return False
        if self.mutability == Mutability.WIRE_ROUTED:
            return False
        return self.bbox_at_rotation is not None

    @property
    def can_shift_anchor(self) -> bool:
        return self.mutability == Mutability.FULLY_MUTABLE


# ----------------------------------------------------------------
# Pool
# ----------------------------------------------------------------


# Clearance margin added when computing collisions, so two items
# don't visually touch even if their bboxes are exactly adjacent.
# Matches ``annotation_collisions.ANNOTATION_CLEAR_RADIUS_MM``.
DEFAULT_CLEAR_RADIUS_MM = 0.5


def _padded(bbox: tuple[float, float, float, float], pad: float) -> tuple[float, float, float, float]:
    x0, y0, x1, y1 = bbox
    return (x0 - pad, y0 - pad, x1 + pad, y1 + pad)


class ObstaclePool:
    """Mutable collection of registered obstacles with collision queries.

    The pool stores obstacles in insertion order, keyed by UUID so
    duplicates are caught and individual obstacles can be removed or
    updated without rewalking the whole list. Collision queries are
    O(N) — fine for solar_charger-scale (a few hundred items). A
    spatial index can be bolted on later if profiling warrants.

    The pool is **not** thread-safe; callers should keep one pool per
    sheet emission and not share across goroutines / threads.
    """

    def __init__(self, *, clear_radius_mm: float = DEFAULT_CLEAR_RADIUS_MM) -> None:
        self._items: dict[str, Obstacle] = {}
        self._insertion_order: list[str] = []
        self._clear_radius_mm = clear_radius_mm
        #: SR-1699 — the sheet's junction dots, rounded to 0.01 mm. NOT obstacles
        #: (a junction has no footprint a placer must avoid); they are the fact
        #: that says whether two crossing wires are CONNECTED. Empty means "this
        #: builder does not know", which is the in-memory geometry path: sch_gd
        #: emits a junction only where >=3 wire ENDPOINTS coincide, never at an
        #: interior crossing, so an empty set is faithful for what it emits.
        self.junctions: set[tuple[float, float]] = set()
        #: SR-3146 — drawn KiCad buses, as facts (``bus_ink``): ``[(a, b)]`` bus
        #: lines and ``[(p, q)]`` bus-entry diagonals. Not obstacles and not wires.
        self.bus_segments: list[tuple] = []
        self.bus_entries: list[tuple] = []
        # #1164, #1220 — the ``(sheet …)`` boxes, and where their pins are: a wire may end there.
        self.sheet_pins: list[tuple[float, float]] = []
        self.sheet_boxes: list[tuple[float, float, float, float]] = []
        #: SR-3431 — the wires a recognised Layer-2 motif drew, as ``[(a, b)]``
        #: segments. A fact, not obstacles: the cross-cluster rule does not
        #: charge a wire lying on them. Empty => unchanged.
        self.motif_segments: tuple = ()

    def add_junction(self, at: tuple[float, float]) -> None:
        self.junctions.add((round(at[0], 2), round(at[1], 2)))

    def has_junction_at(self, at: tuple[float, float],
                        tol: float = 0.3) -> bool:
        """True if a junction dot sits at ``at`` (within ``tol`` mm)."""
        x, y = at
        return any(abs(x - jx) <= tol and abs(y - jy) <= tol
                   for jx, jy in self.junctions)

    # ------------------------------------------------------------
    # Mutation
    # ------------------------------------------------------------

    def add(self, obstacle: Obstacle) -> None:
        """Register an obstacle. Raises ``ValueError`` on duplicate UUID."""
        if obstacle.uuid in self._items:
            raise ValueError(f"obstacle uuid {obstacle.uuid!r} already registered")
        self._items[obstacle.uuid] = obstacle
        self._insertion_order.append(obstacle.uuid)

    def remove(self, uuid: str) -> None:
        """Unregister an obstacle. Idempotent — silently no-ops if missing."""
        if uuid in self._items:
            del self._items[uuid]
            self._insertion_order.remove(uuid)

    def update(self, obstacle: Obstacle) -> None:
        """Replace an existing obstacle by UUID. Insertion order
        preserved. Raises ``KeyError`` if UUID isn't registered."""
        if obstacle.uuid not in self._items:
            raise KeyError(f"obstacle uuid {obstacle.uuid!r} not in pool")
        self._items[obstacle.uuid] = obstacle

    def mark(self) -> int:
        """Opaque marker for the current insertion frontier — the count of
        obstacles registered so far. Pass to :meth:`obstacles_since` to
        recover everything added afterward, in insertion order. Used by the
        per-part registration memo (S6-b1, SR-197) to capture exactly one
        ``_register_symbol`` call's obstacle contribution."""
        return len(self._insertion_order)

    def obstacles_since(self, mark: int) -> list[Obstacle]:
        """Obstacles registered after ``mark`` (a value from :meth:`mark`),
        in insertion order."""
        return [self._items[u] for u in self._insertion_order[mark:]]

    # ------------------------------------------------------------
    # Read
    # ------------------------------------------------------------

    def __len__(self) -> int:
        return len(self._items)

    def __contains__(self, uuid: str) -> bool:
        return uuid in self._items

    def get(self, uuid: str) -> Optional[Obstacle]:
        return self._items.get(uuid)

    def iter_obstacles(self) -> Iterator[Obstacle]:
        """Yield every registered obstacle in insertion order."""
        for uuid in self._insertion_order:
            yield self._items[uuid]

    def iter_kind(self, kind: Kind) -> Iterator[Obstacle]:
        # SR-1062: the same live walk as ``iter_obstacles`` without the nested
        # generator (15 M inner resumes per tps7h4012 build).
        items = self._items
        for uuid in self._insertion_order:
            ob = items[uuid]
            if ob.kind == kind:
                yield ob

    # ------------------------------------------------------------
    # Collision queries
    # ------------------------------------------------------------

    def would_collide(
        self,
        bbox: tuple[float, float, float, float],
        *,
        exclude_uuid: Optional[str] = None,
        exclude_kinds: Iterable[Kind] = (),
    ) -> bool:
        """Return True if ``bbox`` overlaps any registered obstacle.

        ``exclude_uuid`` skips a specific item (useful when querying a
        candidate move for an already-registered obstacle).
        ``exclude_kinds`` skips entire categories — used to ask
        "would this overlap any *body*?" by excluding all
        non-body kinds.
        """
        exclude_kinds = set(exclude_kinds)
        padded_query = _padded(bbox, self._clear_radius_mm)
        for ob in self.iter_obstacles():
            if ob.uuid == exclude_uuid:
                continue
            if ob.kind in exclude_kinds:
                continue
            if bbox_overlap(padded_query, ob.bbox, margin=0.01):
                return True
        return False

    def iter_overlaps(
        self,
        bbox: tuple[float, float, float, float],
        *,
        exclude_uuid: Optional[str] = None,
        exclude_kinds: Iterable[Kind] = (),
    ) -> Iterator[Obstacle]:
        """Yield every obstacle overlapping ``bbox``.

        Order matches insertion order so caller-side reasoning about
        priority can rely on it.
        """
        exclude_kinds = set(exclude_kinds)
        padded_query = _padded(bbox, self._clear_radius_mm)
        for ob in self.iter_obstacles():
            if ob.uuid == exclude_uuid:
                continue
            if ob.kind in exclude_kinds:
                continue
            if bbox_overlap(padded_query, ob.bbox, margin=0.01):
                yield ob

    def count_overlaps(
        self,
        bbox: tuple[float, float, float, float],
        *,
        exclude_uuid: Optional[str] = None,
        exclude_kinds: Iterable[Kind] = (),
    ) -> int:
        """Cheap way to compare two candidate bboxes by collision count."""
        return sum(
            1 for _ in self.iter_overlaps(
                bbox, exclude_uuid=exclude_uuid, exclude_kinds=exclude_kinds,
            )
        )

    # ------------------------------------------------------------
    # Resolution
    # ------------------------------------------------------------

    def resolve(
        self,
        obstacle: Obstacle,
        *,
        shift_distances_mm: Optional[Iterable[float]] = None,
        rotation_candidates: Iterable[int] = (0, 180, 90, 270),
    ) -> Optional[Obstacle]:
        """Find a non-overlapping placement for ``obstacle``.

        Returns a new :class:`Obstacle` (same UUID, possibly different
        rotation/anchor/bbox) or ``None`` if nothing in the allowed
        move set clears every other registered obstacle.

        Move priority (cheapest first):

        1. Original placement (fast path — usually nothing to do).
        2. Rotation at the current anchor, for items whose
           :data:`Mutability` permits rotation.
        3. Anchor shift along cardinal directions, for
           :data:`Mutability.FULLY_MUTABLE` items. Distances scale
           progressively up to ~40 mm by default.

        Items with :data:`Mutability.RIGID` / :data:`HIER_PINNED` /
        :data:`WIRE_ROUTED` return ``None`` immediately if they
        collide — the pool can't move them.

        Caller is responsible for actually adding / updating the
        returned obstacle in the pool; ``resolve`` is read-only.
        """
        if not self.would_collide(obstacle.bbox, exclude_uuid=obstacle.uuid):
            return obstacle  # already clear — caller registers as-is

        # Stage 1: rotation at current anchor.
        if obstacle.can_rotate:
            rotated = self._try_rotations(obstacle, rotation_candidates)
            if rotated is not None:
                return rotated

        # Stage 2: anchor shift (with rotation re-explored each step).
        if obstacle.can_shift_anchor:
            shifts = (
                shift_distances_mm
                if shift_distances_mm is not None
                else tuple(i * 1.27 for i in range(1, 33))
            )
            shifted = self._try_shifts(obstacle, shifts, rotation_candidates)
            if shifted is not None:
                return shifted

        return None

    # ------------------------------------------------------------
    # Resolution helpers
    # ------------------------------------------------------------

    def _try_rotations(
        self,
        obstacle: Obstacle,
        rotation_candidates: Iterable[int],
    ) -> Optional[Obstacle]:
        table = obstacle.bbox_at_rotation or {}
        ax, ay = obstacle.anchor
        item_anchor = obstacle.anchor
        # The table is keyed relative to obstacle.anchor; translate to
        # the candidate anchor (which equals the original here — Stage
        # 1 doesn't shift).
        dx = ax - item_anchor[0]
        dy = ay - item_anchor[1]
        for rot in rotation_candidates:
            if rot == obstacle.rotation_deg:
                # The current rotation is already known to collide
                # (we wouldn't be in resolve() otherwise) — skip it.
                continue
            if rot not in table:
                continue
            bx0, by0, bx1, by1 = table[rot]
            translated = (bx0 + dx, by0 + dy, bx1 + dx, by1 + dy)
            if not self.would_collide(translated, exclude_uuid=obstacle.uuid):
                return replace(
                    obstacle, rotation_deg=rot, bbox=translated,
                )
        return None

    def _try_shifts(
        self,
        obstacle: Obstacle,
        shift_distances_mm: Iterable[float],
        rotation_candidates: Iterable[int],
    ) -> Optional[Obstacle]:
        cardinals = ((0.0, -1.0), (0.0, 1.0), (1.0, 0.0), (-1.0, 0.0))
        ax, ay = obstacle.anchor
        for dist in shift_distances_mm:
            for dx_u, dy_u in cardinals:
                cand_anchor = (ax + dx_u * dist, ay + dy_u * dist)
                # First try keeping the current rotation.
                shifted_bbox = _translate(
                    obstacle.bbox, cand_anchor[0] - ax, cand_anchor[1] - ay,
                )
                if not self.would_collide(shifted_bbox, exclude_uuid=obstacle.uuid):
                    return replace(
                        obstacle, anchor=cand_anchor, bbox=shifted_bbox,
                    )
                # Then try alternate rotations at this shifted anchor.
                table = obstacle.bbox_at_rotation
                if table is None:
                    continue
                for rot in rotation_candidates:
                    if rot == obstacle.rotation_deg:
                        continue
                    if rot not in table:
                        continue
                    bx0, by0, bx1, by1 = table[rot]
                    cand_bbox = _translate(
                        (bx0, by0, bx1, by1),
                        cand_anchor[0] - obstacle.anchor[0],
                        cand_anchor[1] - obstacle.anchor[1],
                    )
                    if not self.would_collide(cand_bbox, exclude_uuid=obstacle.uuid):
                        return replace(
                            obstacle,
                            anchor=cand_anchor,
                            rotation_deg=rot,
                            bbox=cand_bbox,
                        )
        return None


def _translate(
    bbox: tuple[float, float, float, float], dx: float, dy: float,
) -> tuple[float, float, float, float]:
    x0, y0, x1, y1 = bbox
    return (x0 + dx, y0 + dy, x1 + dx, y1 + dy)


# ----------------------------------------------------------------
# Convenience constructors for the common kinds
# ----------------------------------------------------------------


def make_body_obstacle(
    uuid: str, ref: str, bbox: tuple[float, float, float, float],
    *, anchor: Optional[tuple[float, float]] = None,
    ink_shapes: tuple | None = None,
) -> Obstacle:
    """RIGID body obstacle. ``anchor`` defaults to bbox centre; ``ink_shapes``
    (SR-2419) are the symbol's drawn strokes in world coords, when known."""
    if anchor is None:
        anchor = ((bbox[0] + bbox[2]) / 2.0, (bbox[1] + bbox[3]) / 2.0)
    return Obstacle(
        uuid=uuid, kind=Kind.BODY, name=ref,
        anchor=anchor, bbox=bbox,
        mutability=Mutability.RIGID,
        ink_shapes=ink_shapes,
    )


def make_pin_text_obstacle(
    uuid: str, name: str, bbox: tuple[float, float, float, float],
    anchor: tuple[float, float],
) -> Obstacle:
    """RIGID pin-name text obstacle (library-emitted text inside a body)."""
    return Obstacle(
        uuid=uuid, kind=Kind.PIN_TEXT, name=name,
        anchor=anchor, bbox=bbox,
        mutability=Mutability.RIGID,
    )


# Half-width of the pin-tip "obstacle" used for audit checks. The tip
# itself is a 0-d point in KiCad's connectivity model, but a tiny
# bbox lets the audit count wire-interior intersections via the
# usual bbox machinery. 0.05 mm > the emitter's 0.0001 mm coord
# print noise but << the 1.27 mm grid, so legitimate wire endpoints
# AT a pin tip register as bbox overlap (and the wire-vs-pin-tip
# helper filters those out by endpoint check).
_PIN_TIP_HALF_MM = 0.05


def make_pin_tip_obstacle(
    uuid: str, ref: str, pin_number: str, tip: tuple[float, float],
) -> Obstacle:
    """RIGID pin-tip point — the electrical connection coord per
    KiCad's connect-by-coord rule. Used by the audit to detect wires
    whose INTERIOR (strictly between endpoints) passes through a
    pin tip, which silently creates an unintended electrical bond
    between the wire's net and the pin's net. Different from
    :func:`make_pin_text_obstacle` (which covers the pin-name visual
    keepout zone) — pin_tip is the SINGLE connection point only.
    """
    tx, ty = tip
    return Obstacle(
        uuid=uuid, kind=Kind.PIN_TIP, name=f"{ref}.{pin_number}",
        anchor=tip,
        bbox=(tx - _PIN_TIP_HALF_MM, ty - _PIN_TIP_HALF_MM,
              tx + _PIN_TIP_HALF_MM, ty + _PIN_TIP_HALF_MM),
        mutability=Mutability.RIGID,
    )


# Perpendicular half-width of a pin STUB keepout box. The pin LINE itself is
# zero-width, but a foreign part body has no business sitting on it. 0.7 mm is
# enough that a body straddling the pin column (bq25622 C2 between the PMID/SW
# pin lines) registers, while a body a full 1.27 mm grid clear of every pin line
# does not (1.27 - 0.7 = 0.57 mm slack). Tuned so the hand-authored gold == 0.
_PIN_STUB_HALF_MM = 0.7


def make_pin_stub_obstacle(
    uuid: str, ref: str, pin_number: str,
    tip: tuple[float, float], root: tuple[float, float],
    half_mm: float = _PIN_STUB_HALF_MM,
) -> Obstacle:
    """RIGID pin-STUB keepout — the pin LINE from its body-edge ``root`` to its
    electrical ``tip``, inflated by ``half_mm`` perpendicular. A FOREIGN part
    body overlapping this is the binary 'a part is sitting on the pin column'
    defect (scored HARD ``body_over_foreign_pin``). Audit-only, no resolver role
    (like :func:`make_pin_tip_obstacle`)."""
    tx, ty = tip
    rx, ry = root
    x0, x1 = sorted((tx, rx))
    y0, y1 = sorted((ty, ry))
    return Obstacle(
        uuid=uuid, kind=Kind.PIN_STUB, name=f"{ref}.{pin_number}",
        anchor=tip,
        bbox=(x0 - half_mm, y0 - half_mm, x1 + half_mm, y1 + half_mm),
        mutability=Mutability.RIGID,
    )


def make_label_obstacle(
    uuid: str, text: str,
    anchor: tuple[float, float],
    rotation_deg: int,
    bbox_at_rotation: dict[int, tuple[float, float, float, float]],
) -> Obstacle:
    """ANCHOR_LOCKED net-label obstacle."""
    return Obstacle(
        uuid=uuid, kind=Kind.LABEL, name=text,
        anchor=anchor,
        bbox=bbox_at_rotation[rotation_deg],
        rotation_deg=rotation_deg,
        mutability=Mutability.ANCHOR_LOCKED,
        bbox_at_rotation=bbox_at_rotation,
    )


def make_power_symbol_obstacle(
    uuid: str, net_name: str,
    anchor: tuple[float, float],
    rotation_deg: int,
    bbox_at_rotation: dict[int, tuple[float, float, float, float]],
    lib_id: str = "",
) -> Obstacle:
    """ANCHOR_LOCKED power-symbol obstacle."""
    return Obstacle(
        uuid=uuid, kind=Kind.POWER_SYMBOL, name=net_name,
        anchor=anchor,
        bbox=bbox_at_rotation[rotation_deg],
        rotation_deg=rotation_deg,
        mutability=Mutability.ANCHOR_LOCKED,
        bbox_at_rotation=bbox_at_rotation,
        lib_id=lib_id,
    )


# Half-width of the rendered ``(no_connect)`` X glyph.
# KiCad draws a small diagonal X centered on the pin tip — sandbox-
# measured at ~1.7 mm tip-to-tip on a 200-dpi render. Half-width
# 0.85 mm gives a 1.7 × 1.7 bbox centered on the pin.
_NO_CONNECT_HALF_MM = 0.85


def make_no_connect_obstacle(
    uuid: str, ref: str, pin_number: str, pin_pos: tuple[float, float],
) -> Obstacle:
    """``(no_connect)`` X-marker on an explicitly unused pin tip.

    The marker is RIGID — author intent says "this pin is intentionally
    not connected"; anything routed through it would be wrong. Lives
    in the pool so the resolver / trace solver can treat the X area as
    a small keepout.
    """
    px, py = pin_pos
    h = _NO_CONNECT_HALF_MM
    return Obstacle(
        uuid=uuid, kind=Kind.NO_CONNECT, name=f"{ref}.{pin_number}",
        anchor=(px, py),
        bbox=(px - h, py - h, px + h, py + h),
        mutability=Mutability.RIGID,
    )


def make_wire_obstacle(
    uuid: str, net_name: str,
    start: tuple[float, float], end: tuple[float, float],
) -> Obstacle:
    """WIRE_ROUTED inert obstacle for a single wire segment."""
    x0, y0 = start
    x1, y1 = end
    bbox = (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
    # Wires are 1D; give the bbox a small thickness so it actually
    # intersects in the overlap check.
    if bbox[2] - bbox[0] < 0.1:
        bbox = (bbox[0] - 0.05, bbox[1], bbox[2] + 0.05, bbox[3])
    if bbox[3] - bbox[1] < 0.1:
        bbox = (bbox[0], bbox[1] - 0.05, bbox[2], bbox[3] + 0.05)
    midpoint = ((x0 + x1) / 2.0, (y0 + y1) / 2.0)
    return Obstacle(
        uuid=uuid, kind=Kind.WIRE_SEGMENT, name=net_name,
        anchor=midpoint, bbox=bbox,
        mutability=Mutability.WIRE_ROUTED,
    )
