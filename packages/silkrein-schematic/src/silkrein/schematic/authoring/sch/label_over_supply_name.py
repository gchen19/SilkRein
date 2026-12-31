"""A net label printed over the name of a supply symbol (#1165), REPORT-ONLY.

``POWER_SYMBOL × LABEL`` (:func:`pair_classify._power_symbol_x_label`) prices the arrow or
triangle of the symbol against the label, never the name drawn past it: a ``SENSE`` over the
letters of ``+3V3`` leaves neither readable and scores nothing.

The finding is a plain dict in the eyeball report's ``composition`` block, in no tier, and
``score_pool`` never calls this. As a scorer kind it would be an input to the ship guards and
the lever ledgers, which read the same ink frame; that step needs the gate train.
"""
from __future__ import annotations

from .boundary_score_api import _label_text_zone
from .obstacle_pool import Kind, ObstaclePool

BBox = tuple[float, float, float, float]

#: Two texts must share this much in both directions. The boxes are a text model (0.85 of the
#: height per letter, room for a descender), a little larger than the ink, and two texts side
#: by side are no fault.
MIN_SHARED_MM = 0.3


def _shared(a: BBox, b: BBox) -> BBox | None:
    box = (max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3]))
    return box if min(box[2] - box[0], box[3] - box[1]) >= MIN_SHARED_MM else None


def _in_flag(shared: BBox, flag: BBox) -> bool:
    """Does ``shared``, a corner or more of the ``flag``'s box, reach the drawn flag? Its ends
    are points at 45 degrees, so a name in the corner of the box can stand beside it. The
    kind of flag is not in the pool: one with a flat end is read as pointed there too."""
    cx, cy = (flag[0] + flag[2]) / 2.0, (flag[1] + flag[3]) / 2.0
    dx = abs(min(max(cx, shared[0]), shared[2]) - cx)
    dy = abs(min(max(cy, shared[1]), shared[3]) - cy)
    return dx + dy < max(flag[2] - flag[0], flag[3] - flag[1]) / 2.0


def label_over_supply_name(pool: ObstaclePool, glyph_names: dict[str, BBox],
                           ) -> tuple[list[dict], int]:
    """``(findings, names examined)``: each net label whose text lies on the visible name of
    a power symbol, one finding per pair. ``glyph_names`` is ``{power glyph uuid: box of its
    name as drawn}``; a hidden name is not in it. A label's connection pad is not its text."""
    texts = [(lab, _label_text_zone(lab) if lab.kind is Kind.LABEL else lab.bbox)
             for kind in (Kind.LABEL, Kind.GLOBAL_LABEL, Kind.HIER_LABEL)
             for lab in pool.iter_kind(kind)]
    names = {g.uuid: g.name for g in pool.iter_kind(Kind.POWER_SYMBOL)}
    out = []
    for uid, name_box in glyph_names.items():
        name = names[uid]
        for lab, zone in texts:
            box = _shared(zone, name_box)
            if box is None or (lab.kind is not Kind.LABEL and not _in_flag(box, zone)):
                continue
            out.append({
                "kind": "label_over_supply_name", "refs": [name], "items": [lab.uuid, uid],
                "location": [round((box[0] + box[2]) / 2.0, 2),
                             round((box[1] + box[3]) / 2.0, 2)],
                "label": lab.name, "same_net_name": lab.name == name,
                "description": (f"{lab.kind.value} '{lab.name}' is printed over the name of "
                                f"the {name} power symbol"),
            })
    return out, len(glyph_names)
