"""SR-3000 — a motif may not draw through a box an earlier motif reserved.

``LocalLayout.reserved`` is the room a drawn group planned its parts, wires, captions and
flags inside (only the four-pad oscillator asks for any). A later motif whose own drawing
enters it — ``por_rc``'s long reset column, ``vdda_supply_filter``'s cap column down an
MCU's edge — is withdrawn: its parts stay where the solver had them and their nets go by
label or by the router, which keeps out of the box as well. No reserved box, no effect.
"""
from __future__ import annotations

from dataclasses import replace

_SLACK = 0.3
_GRID_MM = 2.54


def _meets(a, b) -> bool:
    return (a[0] < b[2] - _SLACK and b[0] + _SLACK < a[2]
            and a[1] < b[3] - _SLACK and b[1] + _SLACK < a[3])


def enters_reserved(local, ctx) -> bool:
    """Does ``local`` draw a wire, a body or a glyph inside a reserved box?"""
    boxes = ctx.reserved_so_far
    if not boxes:
        return False
    drawn = [(min(w.a[0], w.b[0]) - 0.01, min(w.a[1], w.b[1]) - 0.01,
              max(w.a[0], w.b[0]) + 0.01, max(w.a[1], w.b[1]) + 0.01) for w in local.wires]
    for ref, (xy, rot) in local.placed_parts.items():
        part, symbol = ctx.part_at.get(ref), ctx.symbol_of(ref)
        if part is None or not symbol:
            continue
        from ...sch.geometry import body_world_bbox
        drawn.append(body_world_bbox(
            replace(part, at_mm=xy, rotation_deg=rot,
                    mirror=local.placed_mirror.get(ref, part.mirror)), symbol, ctx.catalog))
    return any(_meets(d, b) for d in drawn for b in boxes)


def step_off_reserved(parts: dict, boxes, free, skip, catalog) -> list[str]:
    """Move each two-pin part of ``free`` standing in a reserved box to the nearest place
    clear of the boxes and of every other body (with a caption's room round it). Parts in
    ``skip`` are not looked at as obstacles: they are moved later. Returns the parts moved."""
    from ...sch.geometry import body_world_bbox

    def box_of(part, pad=0.0):
        try:
            x0, y0, x1, y1 = body_world_bbox(part, part.symbol, catalog)
        except Exception:           # a part with no resolvable symbol covers nothing
            return None
        return (x0 - pad, y0 - pad, x1 + pad, y1 + pad)

    moved = []
    for ref in sorted(free):
        part = parts[ref]
        here = box_of(part, 1.27)
        if here is None or not any(_meets(here, b) for b in boxes):
            continue
        others = [b for r, p in parts.items() if r != ref and r not in skip
                  and (b := box_of(p, 2.54)) is not None]
        steps = sorted(((dx, dy) for dx in range(-12, 13) for dy in range(-12, 13)),
                       key=lambda s: (abs(s[0]) + abs(s[1]), abs(s[1]), s))
        for dx, dy in steps:
            x, y = part.at_mm[0] + dx * _GRID_MM, part.at_mm[1] + dy * _GRID_MM
            trial = box_of(replace(part, at_mm=(x, y)), 1.27)
            if not any(_meets(trial, b) for b in [*boxes, *others]):
                parts[ref] = replace(part, at_mm=(x, y))
                moved.append(ref)
                break
    return moved
