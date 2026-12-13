"""Pin-number/name text obstacles for the legacy emitter.

Moved verbatim out of ``authoring/sch_writer.py`` by SR-604 (lines 1033-1128 of the
pre-split file). Behavior-preserving: no renames, no signature changes, no
logic edits. ``kicad_mcp.authoring.sch_writer`` re-exports every name here.
"""

from __future__ import annotations

from silkroute.parts.authoring.pcb.footprint_registry import default_symbol_for

from .geometry import (
    body_world_bbox as _body_world_bbox,
)
from .geometry import (
    pin_outward_unit as _pin_outward_unit,
)
from .geometry import (
    pin_world_position as _pin_world_position,
)
from .multi_unit_instances import (
    _instance_pin_numbers,
)
from .text_layout import (
    CHAR_WIDTH_RATIO,
)


def _pin_text_obstacles_by_part(
    placed: dict,
    catalog,
) -> dict[str, list[tuple[float, float, float, float]]]:
    """Same as :func:`_pin_text_obstacles` but keyed by part ``ref``.

    Phase 4g step 3 uses this to filter the rail-stagger collision
    check to the rail's OWN part's pin_text zones — the rail's job
    is to escape its own body's pin-name keepout, not every other
    chip's. Without this filter, a U1 pin 14 rail being staggered
    outward would stop only after clearing a neighbouring cap's
    pin_text too, ending up so far out that the connecting wire
    runs visibly close to the cap (decoupler_chain U1.14 vs C3).

    Bbox extent: from pin tip into the body along ``inward`` for
    ``pin_length + lead_gap + text_w``, BUT clamped at the body's
    far edge — pin name text renders INSIDE the body, never past
    it. The formula's worst case overshoots a rotated SOIC-14
    body bottom by ~4 mm (pin_length=7.62 + name text=3.8 vs body
    height 2.54), which then grazes the GND rail emitted just past
    the body. Clamping fixes the mixed_orientations U1 pin 7
    pin_text vs GND rail overlap.
    """
    PIN_TEXT_FONT_MM = 1.27
    PIN_TEXT_HALF_H = PIN_TEXT_FONT_MM / 2.0
    PIN_TEXT_LEAD_GAP_MM = 0.5
    out: dict[str, list[tuple[float, float, float, float]]] = {}
    for ref, part in placed.items():
        lib_id = part.symbol or default_symbol_for(part.ref, part.footprint)
        try:
            pads = _instance_pin_numbers(catalog, lib_id, part)
        except Exception:
            continue
        try:
            body_bb = _body_world_bbox(part, lib_id, catalog)
        except Exception:
            body_bb = None
        bboxes: list[tuple[float, float, float, float]] = []
        for pad in pads:
            try:
                wx, wy = _pin_world_position(part, pad, catalog)
                ox, oy = _pin_outward_unit(part, pad, catalog)
            except Exception:
                continue
            pin_name = catalog.pin_name(lib_id, pad)
            if not pin_name or pin_name == "~":
                continue
            try:
                pin_length = catalog._pins[lib_id][pad].get("length", 0.0)
            except Exception:
                pin_length = 0.0
            text_w = len(pin_name) * PIN_TEXT_FONT_MM * CHAR_WIDTH_RATIO
            ix, iy = -ox, -oy
            total_inward = pin_length + PIN_TEXT_LEAD_GAP_MM + text_w
            ax = wx; ay = wy
            ex = wx + ix * total_inward
            ey = wy + iy * total_inward
            # Clamp the inward endpoint at the body's far edge along
            # the inward axis. Pin name text renders INSIDE the body,
            # never past it — the formula overshoots for parts where
            # pin_length exceeds the body's extent in the inward
            # direction (e.g. SOIC-14 rotated 90° has 2.54 mm body
            # height vs 7.62 mm pin_length).
            if body_bb is not None:
                bx0, by0, bx1, by1 = body_bb
                if ix > 0.5:
                    ex = min(ex, bx1)
                elif ix < -0.5:
                    ex = max(ex, bx0)
                if iy > 0.5:
                    ey = min(ey, by1)
                elif iy < -0.5:
                    ey = max(ey, by0)
            x0, x1 = sorted([ax, ex])
            y0, y1 = sorted([ay, ey])
            bboxes.append((
                x0 - PIN_TEXT_HALF_H, y0 - PIN_TEXT_HALF_H,
                x1 + PIN_TEXT_HALF_H, y1 + PIN_TEXT_HALF_H,
            ))
        if bboxes:
            out[ref] = bboxes
    return out


def _pin_text_obstacles(
    placed: dict,
    catalog,
) -> list[tuple[float, float, float, float]]:
    """Flat list of pin_text bboxes across every placed part. See
    :func:`_pin_text_obstacles_by_part` for the per-part variant and
    bbox-extent rationale (body-clamped formula).
    """
    by_part = _pin_text_obstacles_by_part(placed, catalog)
    return [bb for bbs in by_part.values() for bb in bbs]
