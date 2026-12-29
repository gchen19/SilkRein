"""What :mod:`.panelize` reads off the source board's ``Edge.Cuts``: the bounding box it
cuts each copy as, and the cutouts every copy keeps (#705)."""
from __future__ import annotations

from silkrein.core import sexpr

SHAPED_OUTLINE_WARNING = (
    "the board's outline is not a rectangle (rounded corners, arcs or a notch), and the "
    "panel cuts each copy as its bounding box: have the fab route the real outline, or "
    "panelize there")


def cutouts_of(edges: list) -> tuple[list, bool]:
    """``(the graphics that draw cutouts, is the outline other than a rectangle)``."""
    from silkrein.layout.authoring.pcb.board_shape import cutout_nodes, read_shape
    return cutout_nodes(edges), read_shape(edges)[0] is not None


def _coords(node: list, tag: str) -> tuple[float, float | None]:
    child = sexpr.first(node, tag)
    if child is None or len(child) < 3:
        return None
    try:
        return (float(child[1]), float(child[2]))
    except (TypeError, ValueError):
        return None


def _edge_bbox(tree: list) -> tuple[float, float, float, float]:
    """Bounding box of every ``Edge.Cuts`` graphic in a parsed board."""
    xs: list[float] = []
    ys: list[float] = []
    for node in tree:
        if not isinstance(node, list) or sexpr.value_of(node, "layer") != "Edge.Cuts":
            continue
        for tag in ("start", "end", "mid", "center"):
            pt = _coords(node, tag)
            if pt is not None:
                xs.append(pt[0])
                ys.append(pt[1])
        for xy in sexpr.find_all(node, "xy"):
            if len(xy) >= 3:
                xs.append(float(xy[1]))
                ys.append(float(xy[2]))
    if not xs or not ys:
        msg = ("source board has no Edge.Cuts outline — panelization needs the "
               "board edge to know what to replicate. Emit the board with "
               "build_pcb(emit_outline=True), or give it an explicit "
               "board.size_mm / board.outline_polygon.")
        raise ValueError(msg)
    return (min(xs), min(ys), max(xs), max(ys))
