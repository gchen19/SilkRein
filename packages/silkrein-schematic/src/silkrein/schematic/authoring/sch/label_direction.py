"""Direction-aware per-pin label resolver.

Decides, for a single pin, which way the label stub should extend:
the pin's natural outward direction or the legacy +X convention.

Extracted from :mod:`sch_writer` so the decision logic is unit-
testable in isolation (the old in-build_sch closure could only be
exercised through a full ``build_sch`` call).

Decision tree (when ``direction_aware`` is on):

1. **Strong-left rule.** Pins with ``outward.x < -0.5`` (unambiguously
   left-pointing) ALWAYS use their actual outward. Any +X here forces
   the wire / label back through the part's own body.
2. **Body-overlap gate.** For other pins, check whether the legacy +X
   emit would route the WIRE through a body, OR place the LABEL bbox
   inside a body. If neither happens, preserve legacy +X (don't
   perturb working layouts).
3. **Pin-coincidence guard.** If the outward path would land on another
   part's pin (KiCad bonds nets that touch at pin tips), fall back to
   legacy +X — a body overlap is cosmetic, a phantom net merge is an
   ERC error.

Off (``direction_aware=False``) returns legacy +X unconditionally.
"""
from __future__ import annotations

from typing import Optional

from .constants import PLACEMENT_GRID
from .geometry import segment_crosses_bbox
from .text_layout import annotation_text_bbox

# Re-exported for callers that don't want to also import sch_writer.
PIN_STUB_LENGTH = 2.0 * PLACEMENT_GRID  # = 5.08 mm.
# Cap on how far the pin-coincidence guard extends outward looking
# for a clear path. Matches ``_LABEL_DETOUR_MAX_MM`` in sch_writer.
LABEL_DETOUR_MAX_MM = 15.0


def label_orientation_from_outward(
    outward: tuple[float, float],
) -> tuple[str, int]:
    """``(justify, rotation_deg)`` for a label whose stub extends in
    ``outward``.

    | outward | justify | rotation | text reads toward |
    | (1, 0)  | left    | 0        | +X (legacy)       |
    | (-1, 0) | right   | 0        | -X                |
    | (0, 1)  | left    | 90       | +Y                |
    | (0, -1) | right   | 90       | -Y                |

    Diagonal outward (rare; only on rotated symbols with off-axis
    pin orientations) snaps to the dominant axis.
    """
    ox, oy = outward
    if abs(ox) >= abs(oy):
        return ("left" if ox >= 0 else "right", 0)
    return ("left" if oy >= 0 else "right", 90)


def _path_pin_clear(
    pin_world: tuple[float, float],
    outward: tuple[float, float],
    end_extra_mm: float,
    pin_world_index: dict[tuple[int, int], tuple[str, str]],
    self_ref_pad: tuple[str, str],
) -> bool:
    """True iff every grid cell from pin to the candidate endpoint
    (along ``outward``, in ``PLACEMENT_GRID`` steps) is free of any
    OTHER part's pin.
    """
    n_steps = int(round((PIN_STUB_LENGTH + end_extra_mm) / PLACEMENT_GRID))
    ox, oy = outward
    for k in range(1, n_steps + 1):
        cx = pin_world[0] + ox * PLACEMENT_GRID * k
        cy = pin_world[1] + oy * PLACEMENT_GRID * k
        qx = int(round(cx * 100))
        qy = int(round(cy * 100))
        other = pin_world_index.get((qx, qy))
        if other is not None and other != self_ref_pad:
            return False
    return True


def resolve_label_dir(
    *,
    pin_world: tuple[float, float],
    pin_outward: tuple[float, float],
    label_text: str = "",
    body_bboxes: list[tuple[float, float, float, float]],
    pin_world_index: dict[tuple[int, int], tuple[str, str]],
    self_ref_pad: tuple[str, str],
    direction_aware: bool = True,
) -> tuple[tuple[float, float], str, int]:
    """Return ``(outward, justify, rotation_deg)`` for the given pin's
    label stub.

    Args:
        pin_world: world coord of the pin tip.
        pin_outward: unit vector pointing AWAY from the part body.
        label_text: net name (used to estimate label bbox extent for
            the body-overlap gate). Empty string skips the bbox check.
        body_bboxes: every body bbox on the sheet (own and others).
        pin_world_index: ``(centi-mm_x, centi-mm_y) → (ref, pad)``
            of every pin's world position. Used by the pin-coincidence
            guard.
        self_ref_pad: the calling pin's ``(ref, pad)`` so the guard
            doesn't flag the pin's own tip.
        direction_aware: when False (default emission mode for
            byte-canary fixtures), unconditionally returns the legacy
            +X tuple — preserves byte-equality with pre-direction-aware
            output.

    Returns ``((outward_x, outward_y), justify, rotation_deg)``.
    """
    legacy = ((1.0, 0.0), "left", 0)
    if not direction_aware:
        return legacy
    # 1. Strong-left rule. Pin unambiguously points -X → always flip.
    if pin_outward[0] < -0.5:
        j, r = label_orientation_from_outward(pin_outward)
        return (pin_outward, j, r)
    # 2. Body-overlap gate. Check whether the legacy +X emit would
    # route the WIRE through a body OR place the LABEL bbox inside one.
    plus_x_end = (pin_world[0] + PIN_STUB_LENGTH, pin_world[1])
    label_bb: Optional[tuple[float, float, float, float]] = None
    if label_text:
        label_bb = annotation_text_bbox(
            label_text, plus_x_end, font_size_mm=1.27,
        )
    wire_in_body = False
    for x0, y0, x1, y1 in body_bboxes:
        if segment_crosses_bbox(
            pin_world, plus_x_end, (x0, y0, x1, y1), margin=0.01,
        ):
            wire_in_body = True
            break
        if label_bb is not None and not (
            label_bb[2] <= x0 or label_bb[0] >= x1
            or label_bb[3] <= y0 or label_bb[1] >= y1
        ):
            wire_in_body = True
            break
    if not wire_in_body:
        return legacy
    # 3. Pin-coincidence guard. If the outward path lands on another
    # pin, KiCad bonds the nets — a body overlap is the lesser evil.
    if _path_pin_clear(pin_world, pin_outward, 0.0, pin_world_index, self_ref_pad):
        j, r = label_orientation_from_outward(pin_outward)
        return (pin_outward, j, r)
    extra = PLACEMENT_GRID
    while extra <= LABEL_DETOUR_MAX_MM + 1e-6:
        if _path_pin_clear(
            pin_world, pin_outward, extra, pin_world_index, self_ref_pad,
        ):
            j, r = label_orientation_from_outward(pin_outward)
            return (pin_outward, j, r)
        extra += PLACEMENT_GRID
    return legacy
