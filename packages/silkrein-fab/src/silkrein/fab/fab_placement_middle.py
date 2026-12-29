"""Where a part's middle is, for a placement file with "Mid X" / "Mid Y" (#870).

KiCad's position file gives the footprint's origin, and KiCad's through-hole
footprints have it at pin 1. :data:`RULE` is the one rule used instead. It is
Fabrication-Toolkit's (:data:`SOURCES`), the exporter JLCPCB's own KiCad guide
tells its customers to use; JLCPCB only says "component centroid".

An SMD footprint keeps its origin: KiCad draws it at the pick point, and the
middle of the pads is a worse guess where the pads are one-sided (an FFC
connector, an RF module). Those parts are named, not moved.
"""
from __future__ import annotations

import math

RULE = ("a footprint without the smd attribute: the middle of the box round all its "
        "pads, unplated ones included, at rotation 0, turned with the part; a footprint "
        "with it, or without pads: KiCad's origin")
SOURCES = [
    {"what": "Mid X / Mid Y are 'the X/Y coordinate of the component centroid'",
     "access": "read", "date": "2026-12-29",
     "url": "https://jlcpcb.com/help/article/pick-place-file-for-pcb-assembly"},
    {"what": "the rule (_get_footprint_position)", "access": "read", "date": "2026-12-29",
     "url": "https://github.com/bennymeg/Fabrication-Toolkit/blob/"
            "7f627b6be76081b962161b9eb9fe3a326a18c915/plugins/process.py"},
    {"what": "JLCPCB recommends that exporter", "access": "read", "date": "2026-12-29",
     "url": "https://jlcpcb.com/help/article/how-to-generate-the-bom-and-centroid-file-from-kicad"},
]
#: a part is listed when its origin is further than this from its pads' middle
LISTED_ABOVE_MM = 0.1
#: parts named in one warning
_LIST_CAP = 8


def is_smd(fp: list) -> bool:
    from silkrein.core import sexpr

    attr = sexpr.first(fp, "attr")
    return attr is not None and "smd" in {str(a) for a in attr[1:]}


def _corner_radius(pad: list, w: float, h: float) -> float:
    from silkrein.core import sexpr

    shape, short = str(pad[3]) if len(pad) > 3 else "", min(w, h)
    if shape in ("circle", "oval"):
        return short / 2.0
    if shape == "roundrect":
        return short * float(sexpr.value_of(pad, "roundrect_rratio") or 0.0)
    return 0.0


def pads_middle(fp: list) -> tuple[float, float]:
    """The step from a footprint's origin to the middle of the box round its
    pads, in the footprint's own frame (rotation 0, Y down); ``(0, 0)`` without
    pads. Its pads' own angles are turned back by the footprint's."""
    from silkrein.core import sexpr
    from silkrein.core.pad_copper import file_pad_box
    from silkrein.core.pad_rect import parse_at

    turn = parse_at(fp)[2]
    xs: list[float] = []
    ys: list[float] = []
    for pad in sexpr.find_all(fp, "pad"):
        px, py, angle = parse_at(pad)
        box = file_pad_box((0.0, 0.0, 0.0), pad, (px, py, angle - turn))
        c = abs(math.cos(math.radians(box.angle_deg)))
        s = abs(math.sin(math.radians(box.angle_deg)))
        r = _corner_radius(pad, box.w, box.h)
        u, v = box.w / 2.0 - r, box.h / 2.0 - r
        half_x, half_y = u * c + v * s + r, u * s + v * c + r
        xs += [box.cx - half_x, box.cx + half_x]
        ys += [box.cy - half_y, box.cy + half_y]
    if not xs:
        return 0.0, 0.0
    return (min(xs) + max(xs)) / 2.0, (min(ys) + max(ys)) / 2.0


def place(ref: str, fp: dict, found: dict[str, list[dict]]) -> tuple[float, float]:
    """What to add to KiCad's X / Y (Y up) of one part by :data:`RULE`. A part
    whose origin is not its pads' middle goes into ``found["moved_to_middle"]``,
    or into ``found["kept_at_origin"]`` when the rule leaves it there."""
    mx, my = fp["middle"]
    a = math.radians(fp["rot"])
    dx = mx * math.cos(a) + my * math.sin(a)
    dy = mx * math.sin(a) - my * math.cos(a)
    if math.hypot(dx, dy) > LISTED_ABOVE_MM:
        found["kept_at_origin" if fp["smd"] else "moved_to_middle"].append(
            {"ref": ref, "footprint": fp["lib_id"],
             "dx_mm": round(dx, 4) + 0.0, "dy_mm": round(dy, 4) + 0.0})
    return (0.0, 0.0) if fp["smd"] else (dx, dy)


def _names(parts: list[dict]) -> str:
    more = f"; and {len(parts) - _LIST_CAP} more" if len(parts) > _LIST_CAP else ""
    return "; ".join(f"{p['ref']} {p['dx_mm']:+.2f}, {p['dy_mm']:+.2f} mm"
                     for p in parts[:_LIST_CAP]) + more


def warnings(path: str, vendor: str, report: dict) -> list[str]:
    out = []
    if moved := report["moved_to_middle"]:
        out.append(f"{path}: {len(moved)} part(s) have their KiCad origin away from their "
                   f"middle (pin 1 of a through-hole part); Mid X / Mid Y were moved to the "
                   f"middle of the pads: {_names(moved)}. Check them in {vendor}'s "
                   f"placement preview")
    if kept := report["kept_at_origin"]:
        out.append(f"{path}: {len(kept)} SMD part(s) were left at their KiCad origin, which is "
                   f"not the middle of their pads (the distance to it is given): "
                   f"{_names(kept)}. Check them in {vendor}'s placement preview")
    return out
