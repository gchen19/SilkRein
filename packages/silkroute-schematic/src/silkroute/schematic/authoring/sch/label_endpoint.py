"""Label endpoint selection + orientation for the legacy emitter.

Moved verbatim out of ``authoring/sch_writer.py`` by SR-604 (lines 256-543 of the
pre-split file). Behavior-preserving: no renames, no signature changes, no
logic edits. ``kicad_mcp.authoring.sch_writer`` re-exports every name here.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Optional

from ..trace_solver import (
    perpendicular_crosses as _perpendicular_crosses,
)
from .constants import (
    PIN_STUB_LENGTH,
    PLACEMENT_GRID,
)
from .geometry import (
    bbox_overlap as _bbox_overlap,
)
from .text_layout import (
    annotation_text_bbox as _annotation_text_bbox,
)

# Phase 4c-keepout-tighten-3: Stub-extension cap when the default
# +X label endpoint collides with a body. 15 mm is enough room to
# clear an SOIC-14 body width or step around a typical decoupling
# cap, narrow enough that an unsolvable case still warns rather
# than wandering across the page.
_LABEL_DETOUR_MAX_MM = 15.0


def _label_orientation_from_outward(
    outward: tuple[float, float],
) -> tuple[str, int]:
    """Return ``(justify, rotation_deg)`` for a label whose stub
    extends in ``outward`` direction from the pin.

    The label text must extend AWAY from the body (in the +outward
    direction). KiCad anchors labels at their ``(at …)`` and the
    text reads in the +X direction local to the label after
    rotation. For axis-aligned outward:

    | outward | justify | rotation | text reads toward |
    | (1, 0)  | left    | 0        | +X (legacy)       |
    | (-1, 0) | right   | 0        | -X (anchor right, text left) |
    | (0, 1)  | left    | 90       | +Y                |
    | (0, -1) | right   | 90       | -Y                |

    Diagonal outward (rare; only on rotated symbols with off-axis
    pin orientations) snaps to the dominant axis — preserves a
    sensible fallback rather than emitting a fractional rotation.
    """
    ox, oy = outward
    if abs(ox) >= abs(oy):
        # Horizontal dominant.
        return ("left" if ox >= 0 else "right", 0)
    # Vertical dominant.
    return ("left" if oy >= 0 else "right", 90)


def _label_clear_endpoint(
    pin_world: tuple[float, float],
    label_text: str,
    body_bboxes: list[tuple[float, float, float, float]],
    *,
    outward: tuple[float, float] = (1.0, 0.0),
    own_ref_bbox: Optional[tuple[float, float, float, float]] = None,
    font_size_mm: float = 1.27,
    base_stub_length: float = PIN_STUB_LENGTH,
    text_obstacles: Optional[list[tuple[float, float, float, float]]] = None,
    existing_wires: Optional[list] = None,  # list[trace_solver.WireSegment]
    foreign_pin_on_segment: Optional[
        Callable[
            [tuple[float, float], tuple[float, float], str],
            bool,
        ]
    ] = None,
) -> tuple[float, float]:
    """Phase 4c-keepout-tighten-3 (K32): pick a stub endpoint whose
    rendered label text bbox doesn't overlap any other part body.

    ``outward`` is the unit vector pointing away from the pin's
    symbol body (typically from :func:`pin_outward_unit`). The
    default ``(1.0, 0.0)`` preserves the legacy +X-only behavior
    for callers (synthetic tests, voltage_divider reference flow)
    that haven't migrated. Production call sites in ``build_sch``
    pass each pin's actual outward direction when
    ``direction_aware_labels=True`` so labels on LEFT-side pins
    extend leftward, top-side pins upward, etc., instead of
    plunging into the symbol body.

    When the default outward endpoint's label bbox collides with a
    body, extend the stub along ``outward`` up to
    ``_LABEL_DETOUR_MAX_MM``; cardinal switching is intentionally
    not tried (see in-function rationale on net-merge risk).

    ``own_ref_bbox`` is excluded from collision checks — a wire stub
    naturally touches its own pin, and the label sitting just past
    the pin tip on the body's edge is fine. Other parts' bodies are
    the obstacles.

    ``foreign_pin_on_segment(a, b, net_name)`` (SR-542) reports whether
    the closed segment ``a→b`` touches the tip of a pin that is NOT on
    ``net_name``. A stub that runs over or lands on such a tip BONDS
    the two nets — KiCad emits ``multiple_net_names`` and silently
    discards one of them. That is a short, so it is a HARD reject
    everywhere a candidate is scored, and it is the one condition that
    licenses switching the stub off its own axis (see the rescue block
    at the tail). Passing ``None`` disables the check and restores the
    pre-SR-542 behaviour exactly.

    Returns the chosen ``(x, y)`` for the stub endpoint. If every
    candidate collides, falls back to the default outward endpoint
    silently — the existing K22 audit + K25 warnings carry the
    "couldn't satisfy" signal up to the agent.
    """
    # Phase 4c-keepout-tighten-5: don't exclude the own_ref_bbox.
    # The default +X stub direction can land the label INSIDE the
    # part's own body (when pin outward is -X, e.g. SOIC/Connector
    # with pins on the LEFT side, +X stub goes back into body).
    # That's a real visual catastrophe even though the wire is
    # "touching its own part." The own_ref_bbox kept it from
    # firing on those cases.
    obstacles = list(body_bboxes)
    text_obs = list(text_obstacles or [])
    wires_obs = list(existing_wires or [])
    default_end = (
        pin_world[0] + outward[0] * base_stub_length,
        pin_world[1] + outward[1] * base_stub_length,
    )

    def _bonds_foreign_net(anchor: tuple[float, float]) -> bool:
        """SR-542: true iff the stub ``pin_world → anchor`` touches a pin
        tip belonging to a different net — i.e. the emit would short."""
        if foreign_pin_on_segment is None:
            return False
        return foreign_pin_on_segment(pin_world, anchor, label_text)

    if not obstacles and not text_obs and not wires_obs:
        if not _bonds_foreign_net(default_end):
            return default_end

    def _label_anchor_inside_body(anchor: tuple[float, float]) -> bool:
        """Label STARTS inside a body — visible-catastrophe case
        where the stub_end lands in body interior. Catches labels
        that anchor on top of a symbol regardless of how long the
        text is.
        """
        ax, ay = anchor
        for ox0, oy0, ox1, oy1 in obstacles:
            if ox0 < ax < ox1 and oy0 < ay < oy1:
                return True
        return False

    def _label_midpoint_inside_body(anchor: tuple[float, float]) -> bool:
        """True iff the label's rendered midpoint lies inside another
        part's body bbox.

        Predicate tuned between two extremes:
          - "any bbox overlap" was too loose: labels that nicked a
            body edge tripped a shift, which migrated stubs onto
            neighbor wires and merged nets on round-trip.
          - "anchor inside body" was too tight: labels often start
            in clear space adjacent to a pin and extend rightward
            into the next body — the visible "label cutting through
            U3" failure on Fixture A doesn't fire on anchor-inside.

        Midpoint-inside catches "the label is clearly cutting
        through a body" while leaving labels that merely overhang a
        body's edge alone. Combined with the same-axis extension
        loop, this stays conservative enough to keep round-trip
        connectivity intact.
        """
        bb = _annotation_text_bbox(
            label_text, anchor, font_size_mm=font_size_mm,
        )
        mx = (bb[0] + bb[2]) / 2.0
        my = (bb[1] + bb[3]) / 2.0
        for ox0, oy0, ox1, oy1 in obstacles:
            if ox0 < mx < ox1 and oy0 < my < oy1:
                return True
        return False

    def _label_text_collides(anchor: tuple[float, float]) -> bool:
        """Phase 4c-keepout-tighten-5: any-overlap predicate for text
        obstacles (other labels, Reference / Value text). Text-vs-text
        collision is ALWAYS bad — even an edge nick produces visually
        crowded output where two captions read as one. Use the strict
        bbox-overlap test rather than the body's midpoint-inside.
        """
        if not text_obs:
            return False
        bb = _annotation_text_bbox(
            label_text, anchor, font_size_mm=font_size_mm,
        )
        return any(_bbox_overlap(bb, ob, margin=0.01) for ob in text_obs)

    def _stub_crosses_wire(anchor: tuple[float, float]) -> bool:
        """Phase 4d-trace-tighten-12: true iff the stub from
        ``pin_world`` to ``anchor`` would perpendicular-cross any
        segment in ``existing_wires`` belonging to a DIFFERENT net.

        Same-net wires (rare in the label-fallback path but possible
        via cross-sheet bonding or single-net mixed emission) are
        ignored — they represent legitimate T-junctions, not visual
        crossings.

        Reuses :func:`trace_solver.perpendicular_crosses` so the
        predicate is identical to the one the trace solver uses for
        soft-penalty scoring (tighten-10) — no chance of mismatch.
        """
        if not wires_obs:
            return False
        stub_seg = (pin_world, anchor)
        for w in wires_obs:
            # Same-net wires can legitimately touch — don't count those.
            if getattr(w, "net_name", None) == label_text:
                continue
            if _perpendicular_crosses(stub_seg, (w.a, w.b)):
                return True
        return False

    def _collides(anchor: tuple[float, float]) -> bool:
        return (_label_anchor_inside_body(anchor)
                or _label_midpoint_inside_body(anchor)
                or _label_text_collides(anchor)
                or _stub_crosses_wire(anchor)
                or _bonds_foreign_net(anchor))

    # Default endpoint = pin + base_stub_length along ``outward``.
    end = default_end
    if not _collides(end):
        return end

    # Extend along ``outward`` in 2.54 mm steps up to
    # _LABEL_DETOUR_MAX_MM. Cardinal-direction SWITCHING (turning the
    # stub onto a different axis) is intentionally not tried —
    # switching the stub axis can route the wire into another net's
    # wire endpoint and electrically merge them. Same-axis extension
    # preserves connectivity by construction: the stub stays on its
    # row (or column), just gets longer in the outward direction.
    step = PLACEMENT_GRID
    extra = step
    while extra <= _LABEL_DETOUR_MAX_MM + 1e-6:
        cand = (
            pin_world[0] + outward[0] * (base_stub_length + extra),
            pin_world[1] + outward[1] * (base_stub_length + extra),
        )
        if not _collides(cand):
            return cand
        extra += step

    # Phase 4d-trace-tighten-12: shortened-stub fallback. Same-axis
    # (still ``outward`` — preserves the no-cardinal-switch
    # invariant) but SHORTER than the default. The extension loop
    # above grows the stub outward; a perpendicular wire INTERIOR
    # to the default stub stays interior to every extended stub
    # (extending only enlarges the interior). The only same-axis
    # escape from an interior crossing is to shorten the stub so
    # the crossing wire lies PAST the new endpoint.
    # ``PIN_STUB_LENGTH`` = 2 * ``PLACEMENT_GRID`` so one-grid
    # shorter = 2.54 mm — still long enough for the label text to
    # anchor outside the pin tip. Body / text predicates still
    # apply, so shortening only fires when the 2.54 mm endpoint is
    # clear on all four checks.
    short_length = base_stub_length - PLACEMENT_GRID
    if short_length >= PLACEMENT_GRID - 1e-6:
        short_end = (
            pin_world[0] + outward[0] * short_length,
            pin_world[1] + outward[1] * short_length,
        )
        if not _collides(short_end):
            return short_end

    # SR-542 net-merge rescue. Everything above is same-axis by design:
    # switching cardinals can drop the stub onto another net's wire.
    # But if the default endpoint BONDS a foreign net, staying on axis
    # emits a short — and a short is worse than any collision the
    # no-cardinal-switch rule was protecting against. So: only in that
    # case, scan the other cardinals for the nearest endpoint that is
    # both clear and non-bonding. Directions are tried reverse-first
    # (the true outward for the left-hand pin of a horizontal 2-pin
    # part like ``Device:Crystal``, which is the whole failure mode),
    # then the two perpendiculars.
    if not _bonds_foreign_net(default_end):
        # Give up: original default-outward endpoint. Audit elsewhere
        # will warn.
        return default_end
    ox, oy = outward
    rescue_dirs = ((-ox, -oy), (-oy, ox), (oy, -ox))
    extra = 0.0
    while base_stub_length + extra <= _LABEL_DETOUR_MAX_MM + 1e-6:
        for dx, dy in rescue_dirs:
            cand = (
                pin_world[0] + dx * (base_stub_length + extra),
                pin_world[1] + dy * (base_stub_length + extra),
            )
            if not _collides(cand):
                return cand
        extra += step
    # Every direction bonds or collides. Prefer a non-bonding endpoint
    # even if it collides cosmetically — a wire through a body is
    # recoverable, a merged net is not.
    for dx, dy in rescue_dirs:
        cand = (
            pin_world[0] + dx * base_stub_length,
            pin_world[1] + dy * base_stub_length,
        )
        if not _bonds_foreign_net(cand):
            return cand
    return default_end
