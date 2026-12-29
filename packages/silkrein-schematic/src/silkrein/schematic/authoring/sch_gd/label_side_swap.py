"""#914 — the other side of its anchor, for a label a foreign wire crosses.

``label_uncross`` moves such a label back to its pin or along its own wire. When
neither is open or kept, the label may still read clear where it stands, to the other
side. The candidate must clear the obstacle pool as every candidate there does,
and its text may not run along its own net's wire; ``label_uncross`` then
scores the sheet and keeps the swap under its own rule.
"""
from __future__ import annotations

from .label_repose import _overlaps, _seg_box


def side_swap_candidates(geometry, pool, i: int, uuid: str, hex_nets) -> list[tuple]:
    """``[(anchor, rotation, justify)]``: label ``i`` where it is, reading the other
    way, when that text zone is clear. Empty otherwise."""
    from ..sch.obstacle_pool import Kind
    from .label_uncross import _ALONG_OWN_MAX_MM, _at_point, _text_zone, _zone_blocked
    lab = geometry.labels[i]
    at, rot = tuple(lab.at), int(lab.rotation) % 360
    justify = "" if (lab.justify or "left") == "right" else "right"
    zone = _text_zone(lab, at, rot, justify, hex_nets)
    axis = 0 if rot % 180 == 0 else 1
    for w in geometry.wires:
        if w.net != lab.net or not _overlaps(zone, _seg_box(w.a, w.b)):
            continue
        under = (min(zone[axis + 2], max(w.a[axis], w.b[axis]))
                 - max(zone[axis], min(w.a[axis], w.b[axis])))
        if under > _ALONG_OWN_MAX_MM:
            return []
    own = {uuid} | _at_point(pool, at, (Kind.WIRE_SEGMENT, Kind.PIN_TIP, Kind.PIN_STUB,
                                        Kind.PIN_TEXT))
    return [] if _zone_blocked(pool, zone, own) else [(lab.at, rot, justify)]
