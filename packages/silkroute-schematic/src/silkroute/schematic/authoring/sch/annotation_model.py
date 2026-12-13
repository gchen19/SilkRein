"""The annotation model: tuning constants, priorities, ``AnnotationItem`` and the small bbox /
ordering helpers every stage shares.

Split out of :mod:`annotation_collisions` (SR-1815); re-exported there.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from .geometry import bbox_overlap
from .label_geometry import bboxes_for_label_rotations, bboxes_for_power_symbol_rotations

# Private aliases preserved for callers that still import the
# underscored names (sch_writer, cluster_optimizer, obstacle_pool_parser,
# obstacle_pool_debug). New call sites should import from
# :mod:`label_geometry` directly.
_bboxes_for_label_rotations = bboxes_for_label_rotations
_bboxes_for_power_symbol_rotations = bboxes_for_power_symbol_rotations


# Padding added around each item's bbox before the overlap check. 0.5 mm
# leaves room for the font hinting and KiCad's own ~0.3 mm half-pixel
# slop at typical render DPI.
ANNOTATION_CLEAR_RADIUS_MM = 0.5

# How many outer iterations the resolver takes. Each pass may free
# space for items that bailed previously. Loop exits early as soon as
# the residual overlap count reaches zero; the cap prevents an
# infinite loop when geometry literally has no clear placement for
# every item. Bumped from 6 to 16 because the BQ25622-cluster case
# needs more than 6 rounds of staircase staggering to converge once
# stub reach is extended past 12.7 mm.
MAX_ANNOTATION_SHIFT_ITERS = 16

# Cardinal directions to try when shifting. Tried at each distance step
# below before stepping further out.
_CARDINALS: tuple[tuple[float, float], ...] = (
    (0.0, -1.0), (0.0, 1.0), (1.0, 0.0), (-1.0, 0.0),
)

# 8-direction octants: cardinals + four full-step diagonals. The
# diagonals use (±1, ±1) directly (NOT 1/sqrt(2) normalised) so
# `anchor + dir × dist` lands on the absolute KiCad grid whenever
# `dist` is a multiple of 1.27 mm. Diagonal candidates are sqrt(2)×
# farther than cardinal at the same `dist` step, but Stage 4 is an
# exhaustive min-overlap search (not first-clear) so order doesn't
# matter — every candidate is scored.
#
# Used by Stage 4's body-escape min-overlap fallback: when every
# cardinal at every distance still overlaps a body, a diagonal
# escape route may exist (label stuck between two adjacent bodies
# along the cardinal axes can sometimes slip diagonally between
# them). Stages 1-2 stay cardinal-only — they return the first clear
# candidate, and the first diagonal is sqrt(2)× farther than the
# first cardinal, so cardinal-first preserves their visual style.
_OCTANTS: tuple[tuple[float, float], ...] = (
    (0.0, -1.0), (0.0, 1.0), (1.0, 0.0), (-1.0, 0.0),
    (1.0, -1.0), (1.0, 1.0), (-1.0, 1.0), (-1.0, -1.0),
)

# Shift distances explored, in millimetres, starting at the wire grid and
# scaling up. ``range(1, 33)`` × 1.27 mm runs 1.27 → 40.64 mm so a label
# can detour past a chunky IC (≈ 30 mm wide) when the local cluster is
# tight. The 0.0 step is the "original anchor" probe done separately on
# the fast path.
_GRID_MM = 1.27
_SHIFT_DISTANCES_MM: tuple[float, ...] = tuple(
    i * _GRID_MM for i in range(1, 33)
)

# Rotations to try for an anchor-locked, rotation-free item (plain
# ``(label)``). KiCad's ``(at x y rot)`` rotation is in degrees and only
# 0/90/180/270 are legal for label-class items. Order: try the
# current rotation first (handled by the fast path), then the opposite
# axis (180°), then the two perpendicular orientations.
_ROTATION_CANDIDATES: tuple[int, ...] = (0, 180, 90, 270)

# ``GLOBAL_LABEL_ARROW_LENGTH_MM``, ``GLOBAL_LABEL_LATERAL_MM``, and
# ``LABEL_CONNECTION_PAD_MM`` are now imported from
# :mod:`.label_geometry` (top of file). The module-level re-export
# keeps backwards compatibility for callers that import the constants
# directly from this module.


# Priority order — lower number = "wins" / shifts last. High-priority
# items (power_symbols / hier_labels) keep their position; lower-
# priority items (free_text, labels, dnp_callout) detour around them.
_PRIORITY: dict[str, int] = {
    "power_symbol": 0,
    "hier_label": 1,
    "global_label": 1,
    "free_text": 2,
    "label": 3,
    "dnp_callout": 4,
}

# Known kinds — input items with an unknown kind get the fallback
# priority (last). Listed here for the test suite to enumerate.
KNOWN_KINDS: frozenset[str] = frozenset(_PRIORITY)


@dataclass(frozen=True)
class AnnotationItem:
    """One emittable text object — keyed by ``(kind, name, uuid)`` so
    the post-pass can reorder its emission without losing identity.

    ``kind`` ∈ ``{"label", "hier_label", "global_label", "power_symbol",
    "free_text", "dnp_callout"}``.

    ``anchor`` is the proposed (x, y) before resolution; the resolved
    position replaces this on the returned copy.

    ``text_bbox`` is the rendered footprint in world coords at the
    *current* anchor — relative offsets (bbox_min_x - anchor_x, etc.)
    are recovered by the resolver and re-applied at the shifted
    anchor. This lets the caller compute the bbox once (using its
    domain-specific knowledge of font size, line count, etc.) and
    feed it in.

    Movement axes — two independent locks (a plain ``label`` has
    ``anchor_locked=True, rotation_locked=False`` so the resolver can
    only rotate it; a ``hier_label`` has ``is_pinned=True`` so neither
    moves; ``text``/``text_box`` items have both unlocked):

    - ``anchor_locked``: ``True`` means the (x, y) is contractual
      (e.g. a ``(label)`` wire-endpoint bond — moving it breaks ERC
      ``label_dangling``). Free-text and text_box items leave this
      ``False``.
    - ``rotation_locked``: ``True`` means the rotation is contractual
      (e.g. hier_label parent-pin direction). Plain labels leave this
      ``False`` so the resolver can flip text direction.
    - ``is_pinned``: ``True`` is shorthand for *both* locks. Kept for
      backward compatibility — equivalent to
      ``anchor_locked and rotation_locked``.

    ``rotation_deg`` is the current rotation (0/90/180/270). The
    resolver may change this when ``rotation_locked=False``.
    ``text_bbox_at_rotation`` (when populated) gives the rendered
    bbox at each candidate rotation, anchored at ``anchor``. If a
    caller omits these, the resolver falls back to translating the
    base ``text_bbox`` (i.e. treats rotation as a free shift) which
    is conservative.
    """
    kind: str
    name: str
    uuid: str
    anchor: tuple[float, float]
    direction: str
    text_bbox: tuple[float, float, float, float]
    is_pinned: bool = False
    anchor_locked: bool = False
    rotation_locked: bool = False
    rotation_deg: int = 0
    # Optional precomputed bboxes for each candidate rotation, anchored
    # at ``anchor``. Keys are degrees (0/90/180/270); missing keys mean
    # the resolver can't try that rotation for this item.
    text_bbox_at_rotation: Optional[
        dict[int, tuple[float, float, float, float]]
    ] = None
    # Unit vector pointing AWAY from the pin/symbol the label is bonded
    # to — equal to (anchor - pin_tip) / |anchor - pin_tip|. When set,
    # the resolver may shift the anchor along this axis (extending the
    # wire stub) as an additional degree of freedom on top of rotation.
    # Caller must arrange to rewrite the connecting wire endpoint when
    # the anchor moves.
    outward: Optional[tuple[float, float]] = None
    # Index of the wire block in the assembled ``lines`` list whose
    # endpoint equals this item's anchor. Used by
    # :func:`dedup_annotations_in_lines` to rewrite the wire endpoint
    # when the resolver shifts the label. ``None`` if the item has no
    # bonded wire.
    wire_line_idx: Optional[int] = None
    # How this item bonds to its wire:
    #   ``"endpoint"`` — anchor coincides with one of the wire's two
    #   endpoints. Shifting the label rewrites that endpoint so the
    #   wire follows. (Existing behavior.)
    #   ``"interior"`` — anchor lies strictly between the wire's two
    #   endpoints (the "MCU bus" pattern). Shifting perpendicular to
    #   the wire MUST add a new junction at the old anchor + a new
    #   stub wire from old → new, otherwise connectivity breaks.
    wire_attachment: str = "endpoint"
    # Whether the resolver should try ``-outward`` distances in
    # addition to ``+outward``. Wire-interior labels have no canonical
    # "away from pin" direction — both perpendicular sides of the bus
    # are equally valid candidates, so the resolver picks the one
    # with fewer collisions.
    bidirectional_outward: bool = False
    # Maximum inward shift distance (mm) for endpoint-attached labels
    # whose ``+outward`` direction lands inside a hard body. Allows
    # the resolver to also try shifts TOWARD the wire's other
    # endpoint, shrinking the wire instead of extending it. Capped
    # at (wire_length - 1.27) so the wire stays at least one grid
    # unit long. Default 0.0 means no inward shifts (existing
    # behavior). Only set for endpoint attachments — interior
    # attachments use ``bidirectional_outward`` instead, which
    # creates a new stub rather than rewriting the existing wire.
    inward_shift_cap_mm: float = 0.0
    # Set by the parser when this label has NO wire bonded (no
    # endpoint match, no interior match). Such a label is already
    # ERC-dangling; moving it to a clearer position breaks nothing
    # that wasn't already broken. Lets the free-shift stage rescue
    # labels emitted (by smart-label policy or other emitter logic)
    # at coords inside a body bbox. Test fixtures default to False
    # so manually-constructed AnnotationItem(anchor_locked=True)
    # without a wire keeps its locked behavior — only the parser-
    # built items signal dangling status.
    dangling_label: bool = False
    # World position of the wire's OTHER endpoint — the pin-side
    # endpoint for endpoint-attached labels. The resolver shifts the
    # LABEL end of the wire; this point stays fixed. Used by
    # :func:`_try_outward_shifts` to reject candidate shifts whose
    # extended wire (from this fixed endpoint to the new anchor)
    # would cross a body. ``None`` for interior attachments, items
    # without a bonded wire, and items the parser hasn't been updated
    # to populate (e.g. test fixtures). When ``None``, the wire-vs-
    # body check is skipped.
    wire_other_endpoint: Optional[tuple[float, float]] = None
    # Pin tip the label is bonded to via KiCad's connect-by-coord rule
    # when no explicit wire stub exists. Set by the parser when a
    # ``dangling`` label (no wire bond found) sits at a pin coord.
    # The resolver allows such labels to shift but emits a connecting
    # wire stub from this pin coord to the new anchor at end of pass,
    # preserving the electrical bond. ``None`` when the label has a
    # bonded wire OR truly has no pin under it (which would be an ERC
    # label_dangling regardless).
    pin_tip_bond: Optional[tuple[float, float]] = None

    @property
    def can_shift_anchor(self) -> bool:
        return not (self.is_pinned or self.anchor_locked)

    @property
    def can_rotate(self) -> bool:
        if self.is_pinned or self.rotation_locked:
            return False
        return self.text_bbox_at_rotation is not None

    @property
    def can_extend_stub(self) -> bool:
        """Anchor-locked labels can shift along ``outward`` IF a wire
        is available — endpoint case rewrites the endpoint, interior
        case appends a junction + new stub. Either preserves
        connectivity."""
        if self.is_pinned:
            return False
        if self.outward is None:
            return False
        ox, oy = self.outward
        return (abs(ox) + abs(oy)) > 0.1 and self.wire_line_idx is not None


def _shifted_bbox(
    item: AnnotationItem, new_anchor: tuple[float, float],
) -> tuple[float, float, float, float]:
    """Translate ``item.text_bbox`` to ``new_anchor``.

    ``text_bbox`` is anchored at ``item.anchor``; we record the
    relative offset of each bbox edge from the anchor, then re-apply
    at ``new_anchor``. Avoids recomputing the rendered bbox via the
    font heuristic — the caller already paid that cost.
    """
    ax, ay = item.anchor
    x0, y0, x1, y1 = item.text_bbox
    dx = new_anchor[0] - ax
    dy = new_anchor[1] - ay
    return (x0 + dx, y0 + dy, x1 + dx, y1 + dy)


def _padded(
    bbox: tuple[float, float, float, float], pad: float,
) -> tuple[float, float, float, float]:
    """Expand a bbox by ``pad`` on every side."""
    x0, y0, x1, y1 = bbox
    return (x0 - pad, y0 - pad, x1 + pad, y1 + pad)


def _collides_with_any(
    candidate_bbox: tuple[float, float, float, float],
    obstacles: list[tuple[float, float, float, float]],
) -> bool:
    """Return True if ``candidate_bbox`` overlaps any obstacle.

    Obstacle bboxes are assumed pre-padded by ``ANNOTATION_CLEAR_RADIUS_MM``
    — the resolver pads each obstacle once when building the transient
    list, not on every overlap check.
    """
    for ob in obstacles:
        if bbox_overlap(candidate_bbox, ob, margin=0.01):
            return True
    return False


def _priority_for(kind: str) -> int:
    """Return ranking priority for ``kind`` (lower = wins)."""
    return _PRIORITY.get(kind, max(_PRIORITY.values()) + 1)


def _sort_key(idx: int, item: AnnotationItem) -> tuple:
    """Deterministic ordering: pinned first, then priority, then UUID.

    Pinned items must come first so their bboxes block all subsequent
    candidates. Among non-pinned items, lower-priority value = process
    first → gets the best position. ``uuid`` breaks ties deterministically
    independent of input order, and ``idx`` is the final fallback.
    """
    return (0 if item.is_pinned else 1, _priority_for(item.kind),
            item.uuid, idx)
